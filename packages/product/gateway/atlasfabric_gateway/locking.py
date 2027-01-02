# 单写者锁（实施计划 Task 2 + Phase 7 WIN2）：
# - POSIX：gateway.lock O_EXCL；死进程可接管；释放核验 token；
# - Windows：按当前用户 SID + 规范 root 隔离的操作系统命名互斥体 + 含完整进程身份
#   （pid / creation_time / sid / exe_path / root / instance_id / generation_id）的锁证据文件；
#   禁止调用 os.kill(pid, 0)；句柄拒绝访问视为 unknown，阻止清理或结束进程。
from __future__ import annotations

import errno
import json
import os
import secrets
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import __version__, win_platform
from .config import now_iso


class LockBusy(Exception):
    """已有存活或归属未知的实例持有锁。"""


@dataclass
class LockHandle:
    path: Path
    pid: int
    token: str
    instance_id: str = ""
    identity: dict[str, Any] = field(default_factory=dict)
    os_mutex: Any = None

    def info(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}


def pid_alive_state(
    pid: int,
    *,
    is_windows: bool | None = None,
    win_inspector: Callable[[int], dict[str, Any]] | None = None,
) -> str:
    """三态活性探测：alive | dead | unknown（Windows 走受限进程句柄，绝不调 os.kill）。"""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return "dead"
    use_win = (sys.platform == "win32") if is_windows is None else bool(is_windows)
    if use_win:
        obs = (win_inspector or win_platform.inspect_process)(pid)
        st = obs.get("state")
        if st in ("alive", "dead", "unknown"):
            return st
        return "unknown"
    try:
        os.kill(pid, 0)
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return "dead"
        if exc.errno == errno.EPERM:
            return "unknown"  # 存在但属他人/权限不足
        return "unknown"
    return "alive"


def _pid_alive(
    pid: int,
    *,
    is_windows: bool | None = None,
    win_inspector: Callable[[int], dict[str, Any]] | None = None,
) -> bool:
    """fail-closed 布尔活性：alive 或 unknown 均返回 True，仅明确 dead 返回 False。"""
    return pid_alive_state(pid, is_windows=is_windows, win_inspector=win_inspector) != "dead"


def _holder_blocks_takeover_windows(
    holder: dict[str, Any],
    *,
    win_inspector: Callable[[int], dict[str, Any]],
) -> tuple[bool, str]:
    """Windows 既有 gateway.lock 接管判定（在已持有 OS 互斥体前提下执行）：
    - 无有效 pid / 解析损坏：若文件不可读，保守拒绝（不盲删伪造或损坏锁？仅当确定无活进程才可替换）；
    - observed == dead：允许替换锁文件；
    - observed == unknown（如 ERROR_ACCESS_DENIED）：一律阻止清理；
    - observed == alive：仅当 holder 携带完整身份且与观测身份明确不符（已证实的 PID 复用）
      时才允许在不触碰该进程的前提下替换陈旧锁文件；缺失身份字段的伪造锁或身份相符均阻止。"""
    if not isinstance(holder, dict):
        return True, "corrupt_lock_record"
    raw_pid = holder.get("pid")
    try:
        holder_pid = int(raw_pid or 0)
    except (TypeError, ValueError):
        return True, "invalid_holder_pid"
    if holder_pid <= 0:
        return False, "empty_pid"
    obs = win_inspector(holder_pid)
    st = obs.get("state")
    if st == "dead":
        return False, "holder_dead"
    if st == "unknown":
        return True, f"holder_unknown:{obs.get('reason', 'access_denied')}"
    # st == "alive"
    has_identity = (
        bool(win_platform.normalize_creation_time(holder.get("creation_time")))
        and bool(holder.get("sid"))
        and bool(holder.get("exe_path"))
    )
    if not has_identity:
        return True, "unverified_live_holder"
    matched, _ = win_platform.identity_matches(obs, holder)
    if matched:
        return True, "holder_alive_matched"
    # OS 互斥体已由本进程持有（证明旧网关进程已死），且当前占据该 PID 的是不同进程（哨兵/复用）——
    # 绝不向该进程发信号，仅替换陈旧锁文件。
    return False, "pid_reused_safe_replace"


def acquire(
    root: Path,
    port: int,
    *,
    generation_id: str = "",
    is_windows: bool | None = None,
    win_inspector: Callable[[int], dict[str, Any]] | None = None,
    win_mutex_acquirer: Callable[[Path], Any] | None = None,
    win_mutex_releaser: Callable[[Any], None] | None = None,
    win_identity_fn: Callable[..., dict[str, Any]] | None = None,
) -> LockHandle:
    root = Path(root)
    path = root / "gateway.lock"
    token = secrets.token_hex(16)
    instance_id = secrets.token_hex(12)
    use_win = (sys.platform == "win32") if is_windows is None else bool(is_windows)

    if use_win:
        inspector = win_inspector or win_platform.inspect_process
        acq_mutex = win_mutex_acquirer or win_platform.acquire_os_mutex
        rel_mutex = win_mutex_releaser or win_platform.release_os_mutex
        id_fn = win_identity_fn or win_platform.current_process_identity

        try:
            os_mutex = acq_mutex(root)
        except win_platform.MutexBusy as exc:
            raise LockBusy(
                f"已有 AtlasFabric 实例持有操作系统互斥锁（root {root}）：{exc}"
            ) from exc

        try:
            if path.exists():
                try:
                    holder = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    raise LockBusy(
                        f"gateway.lock 不可读或已损坏（root {root}）；拒绝静默覆盖，请先排查现场"
                    )
                blocked, reason = _holder_blocks_takeover_windows(holder, win_inspector=inspector)
                if blocked:
                    holder_pid = holder.get("pid") if isinstance(holder, dict) else "?"
                    raise LockBusy(
                        f"已有存活或无法核验归属的实例持有锁（pid {holder_pid}，reason={reason}，root {root}）；"
                        f"禁止清理或误杀"
                    )

            ident = id_fn(root, instance_id=instance_id, generation_id=generation_id)
            payload = {
                "pid": ident["pid"],
                "creation_time": win_platform.normalize_creation_time(ident.get("creation_time")),
                "sid": ident.get("sid", ""),
                "exe_path": ident.get("exe_path", ""),
                "root": ident.get("root", win_platform.normalize_root_identity(root)),
                "instance_id": instance_id,
                "generation_id": generation_id,
                "token": token,
                "port": port,
                "version": __version__,
                "started_at": now_iso(),
            }
            tmp = root / f".gateway.lock.{os.getpid()}.{secrets.token_hex(4)}.tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(payload, f)
                    f.flush()
                    os.fsync(f.fileno())
                if sys.platform == "win32":
                    win_platform.restrict_path_acl(tmp)
                os.replace(tmp, path)
                if sys.platform == "win32":
                    win_platform.restrict_path_acl(path)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
            return LockHandle(
                path=path,
                pid=payload["pid"],
                token=token,
                instance_id=instance_id,
                identity=ident,
                os_mutex=os_mutex,
            )
        except BaseException:
            rel_mutex(os_mutex)
            raise

    # POSIX 既有逻辑（保持 Mac/Linux 零行为回归）
    payload = {
        "pid": os.getpid(),
        "token": token,
        "port": port,
        "version": __version__,
        "started_at": now_iso(),
    }
    while True:
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            try:
                holder = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                holder = {}
            holder_pid = int(holder.get("pid", 0) or 0)
            if _pid_alive(holder_pid, is_windows=False):
                raise LockBusy(
                    f"已有 AtlasFabric 实例运行（pid {holder_pid}，root {root}）；"
                    f"如需重启请先 atlasfabric stop"
                )
            os.unlink(path)  # 死锁接管
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        return LockHandle(path=path, pid=payload["pid"], token=token, instance_id=instance_id)


def release(
    handle: LockHandle,
    *,
    win_mutex_releaser: Callable[[Any], None] | None = None,
) -> None:
    try:
        try:
            data = json.loads(handle.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        if data.get("token") == handle.token:  # 只删自己的锁
            handle.path.unlink(missing_ok=True)
    finally:
        if handle.os_mutex is not None:
            (win_mutex_releaser or win_platform.release_os_mutex)(handle.os_mutex)
            handle.os_mutex = None
