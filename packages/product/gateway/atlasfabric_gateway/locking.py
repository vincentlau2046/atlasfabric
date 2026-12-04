# 单写者锁（实施计划 Task 2）：gateway.lock O_EXCL；死进程可接管；释放核验 token。
from __future__ import annotations

import errno
import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .config import now_iso


class LockBusy(Exception):
    """已有存活实例持有锁。"""


@dataclass
class LockHandle:
    path: Path
    pid: int
    token: str

    def info(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError as exc:
        return exc.errno == errno.EPERM  # EPERM = 存在但属他人；ESRCH = 不存在
    return True


def acquire(root: Path, port: int) -> LockHandle:
    path = root / "gateway.lock"
    token = secrets.token_hex(16)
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
            if _pid_alive(holder_pid):
                raise LockBusy(
                    f"已有 AtlasFabric 实例运行（pid {holder_pid}，root {root}）；"
                    f"如需重启请先 atlasfabric stop"
                )
            os.unlink(path)  # 死锁接管
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        return LockHandle(path=path, pid=payload["pid"], token=token)


def release(handle: LockHandle) -> None:
    try:
        data = json.loads(handle.path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if data.get("token") == handle.token:  # 只删自己的锁
        handle.path.unlink(missing_ok=True)
