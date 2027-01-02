"""U3 · T-08——升级计划/申请提交面（HTTP 写口的唯一实现）。

纪律（design.md U3 / af-native-api-contract /admin/upgrade）：
· 材料路径只从私有缓存派生（命名 atlaswork-atlasfabric-<ver>-<sha12>.tgz，
  upgrade plan 落盘）；HTTP body 绝不接受包/URL/命令/路径——多给即 400；
· 确认串=计划标识重放（D1）；实例凭据仅进 digest，零明文过 HTTP/日志；
· 申请同步在册（校验失败即 409 明确原因）后 --handoff detached 交接
  worker——监督接管前任务已持久，断线续查按任务 ID 找回（FR-08）；
· 提交面仅接受 verify_mode=synthetic；真实验证在升级成功后经
  /admin/upgrade/verify 授权面单次发起（T-09/D3——恢复业务后执行）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import upgrade_jobs_view

PLAN_ID_RE = re.compile(r"^[0-9a-f]{64}$")
KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_PLAN_TIMEOUT_S = 120
_APPLY_TIMEOUT_S = 90


def _pkg_root() -> Path:
    manifest = os.environ.get("ATLASFABRIC_PACKAGE_MANIFEST")
    if manifest:
        p = Path(manifest).resolve().parent
        if (p / "bin" / "atlasfabric.cjs").is_file():
            return p
    return Path(__file__).resolve().parents[2]


def _cli() -> Path:
    return _pkg_root() / "bin" / "atlasfabric.cjs"


def _manifest_version() -> str | None:
    try:
        manifest = json.loads((_pkg_root() / "package.json").read_text(encoding="utf-8"))
        version = manifest.get("version")
        if isinstance(version, str) and re.fullmatch(r"0\.1\.(0|[1-9]\d{0,8})", version):
            return version
    except (OSError, ValueError):
        pass
    return None


def cache_lookup(cache_dir: Path, version: str) -> tuple[Path | None, str | None]:
    """私有缓存按版本取材料；0=cache_miss，>1=cache_ambiguous（不猜）。"""
    try:
        matches = sorted(cache_dir.glob(f"atlaswork-atlasfabric-{version}-*.tgz"))
    except OSError:
        matches = []
    if not matches:
        return None, "cache_miss"
    if len(matches) > 1:
        return None, "cache_ambiguous"
    return matches[0], None


def _spawn_cli(root: Path, args: list[str], timeout_s: int) -> tuple[int, str, str]:
    node = shutil.which("node")
    if not node:
        return 127, "", "node 不可用"
    try:
        r = subprocess.run([node, str(_cli()), *args], capture_output=True,
                           text=True, timeout=timeout_s,
                           env={**os.environ, "NODE_OPTIONS": ""})
        return r.returncode, r.stdout or "", r.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", "执行器超时"


def _err_detail(stderr: str) -> str:
    tail = (stderr or "").strip().splitlines()
    return (tail[-1] if tail else "")[:300]


def submit_plan(root: Path, body: dict) -> tuple[int, dict]:
    if not isinstance(body, dict) or set(body) != {"target_version"}:
        return 400, {"error": "bad_request",
                     "detail": "body 仅接受 target_version（材料路径服务端派生，不接受任意路径）"}
    target = body["target_version"]
    if not isinstance(target, str) or not re.fullmatch(r"0\.1\.(0|[1-9]\d{0,8})", target):
        return 400, {"error": "bad_request", "detail": "target_version 须为 0.1.x 正式版本"}
    installed = _manifest_version()
    if installed is None:
        return 409, {"error": "install_ownership_unknown"}
    cache = root / "upgrade-jobs" / "cache"
    src, err = cache_lookup(cache, installed)
    if err:
        return 409, {"error": err, "detail": f"回退包（{installed}）不在私有缓存"}
    dst, err = cache_lookup(cache, target)
    if err:
        return 409, {"error": err, "detail": f"候选包（{target}）不在私有缓存"}
    rc, out, err_out = _spawn_cli(root, [
        "upgrade", "plan", "--root", str(root), "--target-version", target,
        "--source-tgz", str(src), "--target-tgz", str(dst)], _PLAN_TIMEOUT_S)
    if rc == 0:
        try:
            return 200, json.loads(out)
        except ValueError:
            return 500, {"error": "executor_failure", "detail": "计划输出不可解析"}
    if rc == 4:
        return 409, {"error": "plan_invalid", "detail": _err_detail(err_out)}
    if rc == 2:
        return 400, {"error": "bad_request", "detail": _err_detail(err_out)}
    return 500, {"error": "executor_failure", "detail": _err_detail(err_out)}


def submit_job(root: Path, body: dict) -> tuple[int, dict]:
    if not isinstance(body, dict):
        return 400, {"error": "bad_request"}
    plan_id = body.get("plan_id")
    confirmation = body.get("confirmation")
    key = body.get("idempotency_key")
    verify_mode = body.get("verify_mode", "synthetic")
    if not isinstance(plan_id, str) or not PLAN_ID_RE.fullmatch(plan_id):
        return 400, {"error": "bad_request", "detail": "plan_id 形不符"}
    if not isinstance(confirmation, str) or not PLAN_ID_RE.fullmatch(confirmation):
        return 400, {"error": "bad_request", "detail": "confirmation 形不符"}
    if not isinstance(key, str) or not KEY_RE.fullmatch(key):
        return 400, {"error": "bad_request", "detail": "idempotency_key 形不符"}
    if verify_mode != "synthetic":
        return 400, {"error": "verify_mode_unavailable",
                     "detail": "真实验证在升级成功后于任务面板单次授权发起（D3）；提交面仅本地合成验证（默认）"}
    rc, out, err_out = _spawn_cli(root, [
        "upgrade", "apply", "--root", str(root), "--plan", plan_id,
        "--confirm", confirmation, "--idempotency-key", key, "--handoff"], _APPLY_TIMEOUT_S)
    if rc == 0:
        try:
            job_id = json.loads(out)["job_id"]
        except (ValueError, KeyError):
            return 500, {"error": "executor_failure", "detail": "交接输出不可解析"}
        snap = upgrade_jobs_view.job_snapshot(
            root / "upgrade-jobs" / f"job-{job_id}.json")
        if snap is None:
            return 500, {"error": "executor_failure", "detail": "任务在册不可读"}
        return 202, snap
    detail = _err_detail(err_out)
    for marker, code in (
        ("计划未知或已过期", "plan_unknown"),
        ("升级计划已过期（expired）", "plan_expired"),
        ("确认串与计划不匹配（confirmation）", "confirmation_mismatch"),
        ("冲突（conflict）", "plan_conflict"),
        ("锁冲突（lock held）", "upgrade_lock_held"),
        ("注册表忙（registry busy）", "registry_busy"),
    ):
        if marker in detail:
            return 409, {"error": code, "detail": detail}
    if rc == 4:
        return 409, {"error": "apply_invalid", "detail": detail}
    return 500, {"error": "executor_failure", "detail": detail}
