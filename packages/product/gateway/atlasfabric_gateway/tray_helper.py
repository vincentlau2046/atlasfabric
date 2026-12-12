# -*- coding: utf-8 -*-
"""托盘助手后端（块12 O6 S3）——JSON 行协议驱动双平台原生助手。

N-O6-4 裁决（评审）：linux 真桌面显示由 libgio C 助手承担（gdbus CLI
无对象导出能力——S2 的 gdbus 命令序列为降级骨架面）；darwin 同理由
Swift 助手承担。两 helper 共享 tray_protocol 线格式（单 Python 实现）。

后端选择（本模块唯一入口 run）：
- helper 在场（运行时树 `_native/af-tray-helper`；ATLASFABRIC_TRAY_HELPER
  环境变量覆盖——测试/诊断注入点）→ 协议循环；
- 缺席：linux → tray_linux.run gdbus 骨架回退（S2 语义原样）；darwin/
  其他 → 降级 no-op（R-O6-5/N-O6-4 条件 4：缺席降级可发布，绝不阻塞）。

生命周期：stdin 关闭 = helper 退出（EOF 耦合——Python 侧死亡时管道关闭，
helper 随之退出，无需 --parent-pid 二段探测）；quit_tray 事件 → 干净退出；
helper 中途退出/无法启动 → fail-visible exit 1（stderr JSON，同 S2 形）。
状态推送仅在变化时写行（同态去抖沿 S2）；事件排水以 select 兼节拍等待
（timeout=PollScheduler 间隔；自有子网关形态父检查保基值节拍沿 S4）。
"""
from __future__ import annotations

import json
import os
import selectors
import subprocess
import sys
from pathlib import Path

from . import locking, tray_linux, tray_protocol, tray_state

HELPER_ENV = "ATLASFABRIC_TRAY_HELPER"

_CHUNK = 65536


def _fail_visible(message: str) -> None:
    print(json.dumps({"error": "tray_unavailable", "detail": message},
                     ensure_ascii=False), file=sys.stderr, flush=True)


def resolve_helper_path(env=None) -> Path | None:
    """助手制品解析：env 覆盖优先，缺省运行时树 `_native/af-tray-helper`。

    仅接受存在且可执行的文件——覆盖路径失效/制品未随包安装（编译 PR
    前）一律 None（调用方走缺席降级，绝不 fail-visible 于「未安装」）。"""
    env = os.environ if env is None else env
    override = env.get(HELPER_ENV)
    candidates = [Path(override)] if override else \
        [Path(__file__).parent / "_native" / "af-tray-helper"]
    for p in candidates:
        if p.is_file() and os.access(p, os.X_OK):
            return p
    return None


def run(*, root: Path, port: int, parent_pid: int | None = None, env=None,
        state_poller=None, scheduler=None, max_ticks: int | None = None,
        handler=None, owned: bool | None = None, pid_alive=None,
        platform: str | None = None, helper_path=None, popen=None) -> int:
    """托盘助手主循环（双平台归一入口；`__main__` 不再分平台分派）。

    退出码：0=正常/quit_tray/父进程消亡/缺席降级；1=helper 无法启动或
    中途退出（fail-visible——制品在场而坏=打包 bug，响亮失败；缺席≠坏，
    缺席走降级）。"""
    env = os.environ if env is None else env
    plat = platform if platform is not None else sys.platform
    path = helper_path if helper_path is not None else resolve_helper_path(env)

    if path is None:
        if plat.startswith("linux"):
            return tray_linux.run(root=root, port=port, parent_pid=parent_pid,
                                  env=env, state_poller=state_poller,
                                  scheduler=scheduler, max_ticks=max_ticks,
                                  handler=handler, owned=owned,
                                  pid_alive=pid_alive)
        print(json.dumps({"ok": True,
                          "detail": "托盘伴侣：平台助手缺席，降级 no-op"
                                    "（不影响网关）"},
                         ensure_ascii=False), flush=True)
        return 0

    spawn = popen if popen is not None else subprocess.Popen
    try:
        proc = spawn([str(path)], stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE)
    except OSError:
        _fail_visible(f"托盘助手无法启动（{path}）——fail-visible，不影响网关")
        return 1

    owned = tray_linux.resolve_owned(parent_pid, owned)
    menu = tray_linux.menu_layout(owned)
    pid_alive_fn = pid_alive if pid_alive is not None else locking._pid_alive
    poll = state_poller if state_poller is not None else \
        tray_state.make_state_poller(root, port)
    sched = scheduler if scheduler is not None else tray_state.PollScheduler()

    fd = proc.stdout.fileno()
    sel = selectors.DefaultSelector()
    sel.register(fd, selectors.EVENT_READ)
    buf = b""
    last_line: str | None = None
    rc = 0
    stop = False
    try:
        tick = 0
        while not stop and (max_ticks is None or tick < max_ticks):
            tick += 1
            # 随网关生灭（start --tray 形态）：父检查先于轮询（沿 S2/S4）
            if parent_pid is not None and not pid_alive_fn(parent_pid):
                break
            try:
                state = poll()
            except Exception:  # noqa: BLE001 — 状态面防御：按「已停止」保守
                state = None
            line = tray_protocol.encode_state_line(
                state if state in tray_protocol.STATES else "stopped",
                owned, menu)
            if line != last_line:  # 同态去抖（沿 S2：更新失败不落账）
                try:
                    proc.stdin.write(line.encode("utf-8") + b"\n")
                    proc.stdin.flush()
                except (BrokenPipeError, OSError):
                    pass  # helper 已死：交由下方 EOF 检出统一 fail-visible
                else:
                    last_line = line
            # 事件排水（select 兼节拍等待——timeout=轮询间隔）
            timeout = sched.next_interval(state != tray_state.STATE_STOPPED)
            if parent_pid is not None:
                timeout = min(timeout, tray_state.POLL_INTERVAL_S)
            for _key, _ in sel.select(timeout):
                chunk = os.read(fd, _CHUNK)
                if not chunk:
                    _fail_visible("托盘助手中途退出——fail-visible，不影响网关")
                    rc = 1
                    stop = True
                    break
                buf += chunk
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    event = tray_protocol.decode_event_line(
                        raw.decode("utf-8", errors="replace"))
                    if event is None:
                        continue
                    if event["action"] == "quit_tray":
                        stop = True
                        break
                    tray_linux.dispatch_action(handler, event["action"],
                                               root=root, port=port)
                if stop:
                    break
    finally:
        try:
            proc.stdin.close()  # EOF 耦合：helper 读毕即退
        except Exception:  # noqa: BLE001 — 清理面防御
            pass
        try:
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001 — 挂死 helper 兜底击杀
            proc.kill()
        sel.close()
    return rc
