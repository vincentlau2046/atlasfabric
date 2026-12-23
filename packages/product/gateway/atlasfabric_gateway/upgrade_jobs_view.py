"""T-08 · U3 断线续查——任务目录读面（与 bin/upgrade-registry.cjs 同源）。

事实源是包外任务目录 <root>/upgrade-jobs 的 job-*.json（Node 执行器写入）。
网关只读投影：字段白名单（FR-17 脱敏——幂等键、计划引用、本机路径、
实例归属不入 HTTP 面）；损坏文件跳过；缺目录=零任务。
"""

import json
import os

# 与 bin/upgrade-executor.cjs 的 TRANSITIONS 同表同序（双向同步：任一侧改
# 迁移表必须同步另一侧，test_upgrade_jobs_view 的终态钉验证托底）。
_TRANSITIONS = {
    "prepared": ["rehearsed", "failed_precheck"],
    "rehearsed": ["draining", "failed_precheck"],
    "draining": ["backed_up", "cancelled"],
    "backed_up": ["switching"],
    "switching": ["verifying", "rolling_back"],
    "verifying": ["committed", "rolling_back"],
    "committed": ["succeeded"],
    "rolling_back": ["rolled_back", "recovery_required"],
    "succeeded": [],
    "failed_precheck": [],
    "cancelled": [],
    "rolled_back": [],
    "recovery_required": [],
}
_TERMINAL = {k for k, v in _TRANSITIONS.items() if not v}
_STEP_TAIL = 5
_LIST_CAP = 20


def job_snapshot(path):
    """单任务白名单投影；缺失/损坏返回 None。"""
    try:
        with open(path, encoding="utf-8") as f:
            job = json.load(f)
        steps = job.get("steps") or []
        tail = [{"seq": s.get("seq"), "step": s.get("step"),
                 "detail": s.get("detail") or "", "at": s.get("at")}
                for s in steps[-_STEP_TAIL:]]
        created = job.get("createdAt")
        updated = max((s["at"] for s in steps
                       if isinstance(s.get("at"), (int, float))), default=None)
        if updated is None:
            updated = created
        state = job.get("state")
        return {
            "job_id": job.get("jobId"),
            "state": state,
            "terminal": state in _TERMINAL,
            "next_legal": [] if state in _TERMINAL else list(_TRANSITIONS.get(state, [])),
            "rollback_count": job.get("rollbackCount", 0),
            "created_at": created,
            "updated_at": updated,
            "steps_total": len(steps),
            "steps": tail,
            "source": ({"version": job["source"]["version"]}
                       if isinstance(job.get("source"), dict) and job["source"].get("version")
                       else None),
            "target": ({"version": job["target"]["version"],
                        **({"sha256": job["target"]["sha256"]}
                           if job["target"].get("sha256") else {})}
                       if isinstance(job.get("target"), dict) and job["target"].get("version")
                       else None),
            "platform": job.get("platform"),
        }
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def list_job_snapshots(jobs_dir):
    """按 createdAt 倒序的任务快照清单；损坏文件跳过，缺目录=空。"""
    try:
        names = sorted(os.listdir(jobs_dir))
    except OSError:
        return []
    out = []
    for name in names:
        if not (name.startswith("job-") and name.endswith(".json")):
            continue
        snap = job_snapshot(os.path.join(jobs_dir, name))
        if snap is None:
            continue
        out.append(snap)
    out.sort(key=lambda s: s.get("created_at") or 0, reverse=True)
    return out[:_LIST_CAP]
