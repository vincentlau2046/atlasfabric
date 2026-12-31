"""本地推理 P1 · R4c-b 受约束回收完成事务（8210729022①②/F4⑤/⑥轮）。

唯一完成入口（本模块 ``reclaim_completion``）：单一 decision lock 段内
**事务归属先核**（行身份+原 CAS mark 全 dict 相等，先于一切副作用）→
**入口内以原始读器自跑**退场/资源/同代身份核验（不消费调用方布尔
verdict）→顺序协调可恢复阶段：confirmed 收据行内持久→容器移除（②已
核明确缺席不重发 rm；否则 rm+事后 inspect 验缺席，rm 退出码/文案不构
成证据）→账面阶段（回调执行+以 record/entry/副本
读器核对持久化结果）→**物理删行最后**。任何拒绝/失败/核验不可判定=
零写保留阻断（同代重入恢复）。收据仅恢复定位；删除授权只经由本入口。

层序：engines → 本模块 → {host_leases, device_contract}（无环）。
锁内读器须有界且不重入宿主锁（engines 注入面均有 timeout/纯文件写）。
"""
from __future__ import annotations

import json

from . import device_contract
from . import host_leases


def _docker_inspect(readers: dict, cid: str):
    """docker inspect 全载荷读（rc/stdout/stderr 三元语义由读器保留）。"""
    return readers["docker"](["docker", "inspect", "--format",
                              "{{json .}}", cid])


def _docker_exit_state(readers: dict, completion: dict, cid: str,
                       expect_instance: str, expect_generation: int,
                       *, allow_missing: bool) -> tuple[bool, bool,
                                                        str | None]:
    """docker 退场+同代身份核（入口语义）：显式布尔 Running+四元组
    （Id/af.instance/af.generation/HostPort/DeviceRequests）。返回
    (exited, absent, err)；err 非 None=不可判定/身份不符；absent=True=
    本轮已核「原 CID 明确缺席」（仅 allow_missing=confirmed 在案时可达，
    docker inspect 语义 No such object）——容器阶段据此不重发 rm。
    allow_missing（confirmed 在案）：对象不存在=已核停机容器已移除的
    一致态。"""
    ins = _docker_inspect(readers, cid)
    if getattr(ins, "returncode", 1) != 0:
        if allow_missing and "no such object" \
                in (getattr(ins, "stderr", "") or "").lower():
            return True, True, None
        return False, False, "inspect_unreadable"
    try:
        data = json.loads(ins.stdout or "{}")
        device_contract.inspect_payload_verdict(
            data, cid=cid, expect_instance=expect_instance,
            expect_generation=expect_generation,
            host_port=completion["port"],
            container_port=completion.get("container_port"),
            device_value=completion.get("device_value"),
            require_running=False)
    except ValueError as exc:
        return False, False, f"inspect_invalid:{exc}"
    except Exception:  # noqa: BLE001 — 读器异常=不可判定
        return False, False, "inspect_unreadable"
    running = data.get("State", {}).get("Running")
    if running is not True and running is not False:
        return False, False, "running_not_boolean"
    return (running is not True), False, None


def reclaim_completion(state_dir: str, *, resource_key: str, root: str,
                       instance_id: str, generation: int, mark: dict,
                       receipt: dict, readers: dict, completion: dict,
                       stages: dict, clock=device_contract.time.time) -> dict:
    """唯一受约束完成入口（物理删租约最后；收据仅恢复定位）。

    readers（原始观测/操作读器；锁内有界、不重入宿主锁）：
      stat       fn(pid)->start_time|None          进程退场核
      occupancy  fn()->rows|None                   资源核（归一化后注入）
      port       fn(port)->pid|None（抛错=不可判定）资源核
      docker     fn(argv, timeout=...)（docker 形必填）退场/移除核
      record     fn()->实例记录 dict|None           账面核（完成标记）
      entry      fn()->运行账 entry|None            账面核（已摘除）
      receipt_file fn()->文件收据 dict|None          账面核（副本落定）

    completion：{"form": "process"|"docker", "port", "container_port",
                 "device_value", "container_id"}（同代身份/四元组期望形）。
    stages：{"ledger": fn(final_receipt)->bool}（账面执行回调——真伪由
    record/entry/receipt_file 读器事后核对，不只认布尔返回）。

    阶段序（任一失败=保留阻断，行内 confirmed=恢复定位，同代重入）：
    ①事务归属（行身份+原 mark 全等）→②原始读器核验（退场/资源/身份，
    用锁内当前行）→③confirmed 收据行内持久→④容器移除+验缺席（已明确
    缺席不重发 rm；缺席证明只认事后 inspect）→⑤账面
    执行+持久化结果核对→⑥物理删行最后。"""
    fd = host_leases.acquire_decision_lock(state_dir)
    try:
        now = clock()
        leases = host_leases._load_leases(state_dir)
        rec_row = leases.get(resource_key)
        # —— ①事务归属（先于一切副作用）——
        if (not host_leases._valid_row(rec_row)
                or rec_row.get("resource_key") != resource_key
                or rec_row.get("state") not in ("lease", "pending_verify")
                or rec_row.get("root") != root
                or rec_row.get("instance_id") != instance_id
                or rec_row.get("generation") != generation):
            return {"released": False, "reason": "identity_mismatch"}
        m = rec_row.get("reclaiming")
        if not isinstance(m, dict) or dict(mark or {}) != m:
            return {"released": False, "reason": "mark_mismatch"}
        if not isinstance(readers, dict):
            return {"released": False, "reason": "readers_required"}
        form = completion.get("form") if isinstance(completion, dict) \
            else None
        if form not in ("process", "docker"):
            return {"released": False, "reason": "completion_form_required"}
        # —— ②原始读器核验（用锁内当前行）——
        prev = rec_row.get("reclaim_receipt")
        prev_confirmed = isinstance(prev, dict) \
            and prev.get("attempt") == "confirmed_exit" \
            and prev.get("instance_id") == instance_id \
            and prev.get("generation") == generation
        # 退场核
        absent_at_exit = False
        if form == "docker":
            cid = completion.get("container_id")
            if not (isinstance(cid, str) and cid):
                return {"released": False, "reason": "exit_no_container_id"}
            exited, absent_at_exit, err = _docker_exit_state(
                readers, completion, cid, instance_id, generation,
                allow_missing=prev_confirmed)
            if err is not None or not exited:
                return {"released": False,
                        "reason": f"exit_verify_failed:{err}"}
        else:
            holder = rec_row.get("holder") if isinstance(
                rec_row.get("holder"), dict) else {}
            try:
                hv = device_contract.holder_verdict(
                    holder.get("pid"), holder.get("start_time"),
                    stat_reader=readers.get("stat"),
                    exists=readers.get("exists"))
            except Exception:  # noqa: BLE001 — 读器异常=不可判定
                hv = "unknown"
            if hv != "exited":
                return {"released": False,
                        "reason": f"exit_verify_failed:{hv}"}
        # 资源核
        try:
            po = readers.get("port")(completion["port"])
        except Exception:  # noqa: BLE001 — 探测异常=不可判定
            po = "probe-failed"
        if resource_key == device_contract.UNIFIED_MEMORY_DOMAIN:
            darwin_rel_fn = readers.get("darwin_release")
            if not callable(darwin_rel_fn):
                return {"released": False, "reason": "resource_undetermined"}
            holder = rec_row.get("holder") if isinstance(
                rec_row.get("holder"), dict) else {}
            try:
                rel = darwin_rel_fn(holder.get("pid"))
            except Exception:  # noqa: BLE001 — 采集异常=观测失败
                rel = None
            if not isinstance(rel, dict) or rel.get("released") is None:
                return {"released": False, "reason": "resource_undetermined"}
            if device_contract.resource_available_verdict([
                    {"source": "darwin_footprint",
                     "free": rel.get("footprint_clear")},
                    {"source": "darwin_pgid",
                     "free": rel.get("pgid_clear")},
                    {"source": "port_check", "free": po is None}]) \
                    != "available":
                return {"released": False, "reason": "resource_not_available"}
        else:
            try:
                occ = readers.get("occupancy")()
                occ_rows = occ if isinstance(occ, list) else None
            except Exception:  # noqa: BLE001 — 采集异常=观测失败
                occ_rows = None
            occ_free = device_contract.target_card_free(occ_rows, resource_key)
            if occ_free is None:
                return {"released": False, "reason": "resource_undetermined"}
            if device_contract.resource_available_verdict([
                    {"source": "compute_apps", "free": occ_free},
                    {"source": "port_check", "free": po is None}]) \
                    != "available":
                return {"released": False, "reason": "resource_not_available"}
        # 同代身份核（锁内当前行端口面）
        if rec_row.get("port") is not None \
                and completion.get("port") is not None \
                and rec_row.get("port") != completion.get("port"):
            return {"released": False, "reason": "identity_port_mismatch"}
        # 配置身份绑定（F4 巡检并入：entry 缺失面不豁免）——实例记录经
        # record 原始读器实核：同代+规范化配置指纹与本次声明一致；缺证/
        # 漂移=保留原租约
        try:
            rec_doc = readers.get("record")()
        except Exception:  # noqa: BLE001 — 读器异常=缺证
            rec_doc = None
        if not isinstance(rec_doc, dict):
            return {"released": False, "reason": "identity_record_unreadable"}
        if (rec_doc.get("instance_id") != instance_id
                or rec_doc.get("generation") != generation):
            return {"released": False, "reason": "identity_record_mismatch"}
        fp = rec_doc.get("config_fingerprint")
        if (not isinstance(fp, str) or not fp
                or completion.get("spec_fp") != fp):
            return {"released": False,
                    "reason": "identity_fingerprint_mismatch"}
        # —— ③confirmed 收据行内持久（调用方 attempt 字段不信任）——
        if prev_confirmed:
            final = dict(prev)                    # 幂等沿用（不可重写）
        else:
            base = dict(receipt or {})
            if (base.get("instance_id") != instance_id
                    or base.get("generation") != generation):
                return {"released": False,
                        "reason": "receipt_identity_mismatch"}
            final = {**base, "attempt": "confirmed_exit",
                     "signal_owner": m.get("signal_owner"),
                     "verifier": {"exit": "pass", "resource": "pass",
                                  "identity": "pass"},
                     "mark": dict(m), "confirmed_at": now}
        rec_row["reclaim_receipt"] = final
        leases[resource_key] = rec_row
        try:
            host_leases._save_leases(state_dir, leases)
        except OSError:
            return {"released": False, "reason": "receipt_write_failed"}
        # —— ④容器移除+事后验缺席（docker 形；⑧轮 8215082169/F4）——
        # ② 已核「原 CID 明确缺席」（confirmed 冷恢复）→ 不重发 rm：对
        # 可能已复用 CID 的目标盲发 rm 是越权副作用；同一 CID 仍在（②已
        # 核本代身份、Running=False）才 rm。rm 的退出码/文案（No such
        # object / No such container 等差异）不构成任何证据——缺席证明
        # 只由事后 inspect 给出；仍见同 CID/不可判定=保留租约。
        if form == "docker" and not absent_at_exit:
            cid = completion.get("container_id")
            try:
                readers["docker"](["docker", "rm", cid])
            except Exception:  # noqa: BLE001 — rm 异常不裁决，交由缺席核验
                pass
            ins2 = _docker_inspect(readers, cid)
            rc2 = getattr(ins2, "returncode", 1)
            if rc2 == 0 or "no such object" \
                    not in (getattr(ins2, "stderr", "") or "").lower():
                # rm 后 inspect 仍见同 CID/不可判定=缺席未证明=阶段未真实
                # 完成
                return {"released": False, "reason": "container_still_there",
                        "receipt": dict(final)}
        # —— ⑤账面执行+持久化结果核对（不只认布尔返回）——
        ledger_fn = (stages or {}).get("ledger") \
            if isinstance(stages, dict) else None
        if not callable(ledger_fn):
            return {"released": False, "reason": "ledger_stage_required",
                    "receipt": dict(final)}
        try:
            ok = ledger_fn(final)
        except Exception:  # noqa: BLE001 — 回调异常=未落定
            ok = False
        if ok is not True:
            return {"released": False, "reason": "ledger_stage_failed",
                    "receipt": dict(final)}
        try:
            rec_now = readers.get("record")()
            entry_now = readers.get("entry")()
            file_receipt = readers.get("receipt_file")()
        except Exception:  # noqa: BLE001 — 核读器异常=未落定
            rec_now = entry_now = file_receipt = None
        marker_ok = isinstance(rec_now, dict) \
            and rec_now.get("reclaim_completed") == final
        entry_ok = entry_now is None
        # ⑦（8213581255②）：副本须与本次 final 收据**全等**（同身份/同代/
        # 同 mark 绑定随全等成立）——旧代/他实例 confirmed 副本不构成落定
        copy_ok = isinstance(file_receipt, dict) and file_receipt == final
        if not (marker_ok and entry_ok and copy_ok):
            return {"released": False, "reason": "ledger_not_landed",
                    "receipt": dict(final)}
        # —— ⑥物理删行最后 ——
        leases = host_leases._load_leases(state_dir)
        rec_row = leases.get(resource_key)
        if (not host_leases._valid_row(rec_row)
                or rec_row.get("resource_key") != resource_key
                or rec_row.get("root") != root
                or rec_row.get("instance_id") != instance_id
                or rec_row.get("generation") != generation):
            return {"released": False, "reason": "identity_mismatch"}
        m_now = rec_row.get("reclaiming")
        if not isinstance(m_now, dict) or dict(mark or {}) != m_now:
            return {"released": False, "reason": "mark_mismatch",
                    "receipt": dict(final)}
        del leases[resource_key]
        try:
            host_leases._save_leases(state_dir, leases)
        except OSError:
            return {"released": False, "reason": "delete_write_failed",
                    "receipt": dict(final)}
        return {"released": True, "confirmed": True,
                "receipt": dict(final)}
    finally:
        host_leases.release_decision_lock(fd)
