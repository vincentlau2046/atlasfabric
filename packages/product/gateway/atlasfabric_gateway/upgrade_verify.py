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
import re
import time as _time
import uuid as _uuid

from . import upgrade_jobs_view

_ALLOWED_OUTCOMES = ("ok", "rate_limited", "timeout", "failed")
_JOB_ID_SHAPE = re.compile(r"^[0-9a-f]{16}$")

# 账本边界脱敏（安全复审）：上游错误文本可能回显凭据形态串——入账本前
# 统一抹除（sk-af-* 访问密钥、Bearer 头、长十六进制 token 形）。
_SECRET_SHAPES = re.compile(
    r"(sk-[A-Za-z0-9._-]{6,}|Bearer\s+\S+|[A-Fa-f0-9]{32,})")


def _redact(text: str) -> str:
    return _SECRET_SHAPES.sub("[REDACTED]", text)


def _pid_alive(pid: int) -> bool:
    import sys
    if sys.platform == "win32":
        from . import win_platform
        return win_platform.inspect_process(pid).get("state") != "dead"
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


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
    # 授权绑定在册任务且升级已成功（生命周期门：终态 succeeded 才可复核；
    # 安全复审：非成功态一律拒绝——快照是权威事实源）
    snap = upgrade_jobs_view.job_snapshot(
        os.path.join(root, "upgrade-jobs", f"job-{job_id}.json"))
    if snap is None:
        return 404, {"error": "job_not_found"}
    if mode == "real" and (not snap.get("terminal") or snap.get("state") != "succeeded"):
        return 409, {"error": "job_not_verifiable",
                     "detail": f"任务 {job_id} 状态 {snap.get('state')}——真实验证仅在升级成功后可发起"}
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
    # 读/判/写全程串行（安全复审：TOCTOU 会让并发结果互相覆盖）——每任务
    # 持久锁文件 + fcntl.flock 排它锁：内核代持、进程死亡自动释放、永不开锁
    # 文件本身（unlink 型接管有 compare-then-delete 竞态，弃用）。
    try:
        import fcntl
    except ImportError:
        fcntl = None  # type: ignore[assignment]
    lock_path = os.path.join(root, "upgrade-jobs", f"verify-{job_id}.lock")
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    deadline = _time.time() + 10.0
    while True:
        try:
            if fcntl is not None:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                import msvcrt
                os.lseek(lock_fd, 0, os.SEEK_SET)
                msvcrt.locking(lock_fd, msvcrt.LK_NBLCK, 1)
            break
        except OSError:
            if _time.time() >= deadline:
                os.close(lock_fd)
                return 409, {"error": "verify_busy", "detail": "结果回写进行中，稍后重试"}
            _time.sleep(0.05)
    try:
        rec = _load(root, job_id)
        if rec is None:
            return 409, {"error": "verify_grant_missing",
                         "detail": f"授权记录缺失：{job_id}（真实验证须先经授权面）"}
        if rec.get("outcome") is not None:
            return 200, rec  # 幂等回读：已定结果不覆盖
        rec["outcome"] = outcome
        rec["detail"] = _redact(str(detail or ""))[:300]
        rec["resolved_at"] = _time.time()
        path = _verify_path(root, job_id)
        # 唯一临时名（pid+随机）+ 同目录原子替换
        tmp = f"{path}.tmp-{os.getpid()}-{_uuid.uuid4().hex[:12]}"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return 200, rec
    finally:
        # 只释 flock、绝不开锁文件（unlink 会让后续等待者 flock 到新 inode，
        # 序列化失效——安全复审要求的持久锁文件语义）
        if fcntl is not None:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        else:
            import msvcrt
            os.lseek(lock_fd, 0, os.SEEK_SET)
            msvcrt.locking(lock_fd, msvcrt.LK_UNLCK, 1)
        os.close(lock_fd)


def verify_status(root, job_id: str):
    """授权账本状态读面；缺失/损坏=None。"""
    if not _JOB_ID_SHAPE.fullmatch(job_id):
        return None
    return _load(root, job_id)
