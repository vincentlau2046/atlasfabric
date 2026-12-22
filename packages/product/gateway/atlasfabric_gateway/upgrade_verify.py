"""T-09 · U3 客户端复核 D3——网关授权面（与 bin/upgrade-verify.cjs 同源同形）。

账本=任务目录 verify-<jobId>.json（CLI 与控制台共用一份事实）：
· real 授权即消费位（O_EXCL 原子先落盘后请求；二次授权 409——结果未知
  （outcome 空）时明示「待复核」，禁止自动补发）；
· synthetic 不占授权位（默认零外部调用，可重复）；
· outcome 一经写入不可覆盖（迟到结果不改写待复核判定）；
· 零凭据明文（token 只进请求头，不入账本）。
"""

from __future__ import annotations

import json
import os

from . import upgrade_jobs_view

_ALLOWED_OUTCOMES = ("ok", "rate_limited", "timeout", "failed")
_JOB_ID_SHAPE = __import__("re").compile(r"^[0-9a-f]{16}$")


def _verify_path(root, job_id: str):
    return os.path.join(root, "upgrade-jobs", f"verify-{job_id}.json")


def _load(root, job_id: str):
    try:
        with open(_verify_path(root, job_id), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def grant_verify(root, body: dict) -> tuple[int, dict]:
    if not isinstance(body, dict):
        return 400, {"error": "bad_request"}
    job_id = body.get("job_id")
    mode = body.get("mode")
    if not isinstance(job_id, str) or not _JOB_ID_SHAPE.fullmatch(job_id):
        return 400, {"error": "bad_request", "detail": "job_id 形不符"}
    if mode not in ("synthetic", "real"):
        return 400, {"error": "bad_request", "detail": "verify mode 非法：仅 synthetic|real"}
    # 授权绑定在册任务（FR：单次授权和任务绑定）
    if upgrade_jobs_view.job_snapshot(
        os.path.join(root, "upgrade-jobs", f"job-{job_id}.json")) is None:
        return 404, {"error": "job_not_found"}
    if mode == "synthetic":
        return 200, {"job_id": job_id, "mode": mode,
                     "grant": f"syn-{job_id[:8]}"}
    path = _verify_path(root, job_id)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        prev = _load(root, job_id)
        pending = prev is not None and prev.get("outcome") is None
        return 409, {"error": "verify_already_consumed",
                     "detail": f"任务 {job_id} 的真实验证已发起"
                               + ("且结果未知（待复核）——按 D3 禁止自动补发" if pending else "")}
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"job_id": job_id, "mode": "real",
                       "consumed_at": __import__("time").time(), "outcome": None},
                      f, ensure_ascii=False, indent=2)
    except OSError:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise
    return 200, {"job_id": job_id, "mode": "real", "grant": f"real-{job_id[:8]}"}


def record_outcome(root, body: dict) -> tuple[int, dict]:
    if not isinstance(body, dict):
        return 400, {"error": "bad_request"}
    job_id = body.get("job_id")
    outcome = body.get("outcome")
    detail = body.get("detail")
    if not isinstance(job_id, str) or not _JOB_ID_SHAPE.fullmatch(job_id):
        return 400, {"error": "bad_request", "detail": "job_id 形不符"}
    if outcome not in _ALLOWED_OUTCOMES:
        return 400, {"error": "bad_request", "detail": f"outcome 非法：{outcome}"}
    rec = _load(root, job_id)
    if rec is None:
        return 409, {"error": "verify_grant_missing",
                     "detail": f"授权记录缺失：{job_id}（真实验证须先经授权面）"}
    if rec.get("outcome") is not None:
        return 200, rec  # 幂等回读：已定结果不覆盖
    rec["outcome"] = outcome
    rec["detail"] = str(detail or "")[:300]
    rec["resolved_at"] = __import__("time").time()
    path = _verify_path(root, job_id)
    tmp = f"{path}.tmp-{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return 200, rec


def verify_status(root, job_id: str):
    """授权账本状态读面；缺失/损坏=None。"""
    if not _JOB_ID_SHAPE.fullmatch(job_id):
        return None
    return _load(root, job_id)
