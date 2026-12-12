# 块12 O6 S2：Linux SNI 托盘——Python stdlib + `gdbus` 子进程驱动
# StatusNotifierItem（零新 Python 依赖，R-O6-2）。
# S1 先落入口骨架：无头判定（is_headless）+ run() 占位（gdbus 驱动实现 = S2）；
# 命令序列形态、可注入 runner、菜单模型与 handler 分派由 S2 补齐。
from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping


def is_headless(env: Mapping[str, str] | None = None) -> bool:
    """R-O6-2：无 DISPLAY 且无 WAYLAND_DISPLAY → 无头环境（静默跳过）。"""
    env = os.environ if env is None else env
    return not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))


def run(*, root: Path, port: int, parent_pid: int | None = None) -> int:
    """托盘主循环入口（S1 占位：gdbus 驱动 SNI 实现 = S2）。

    契约（S2 兑现）：无头 → 静默 0；gdbus 缺失 → fail-visible（退出码 1，
    不炸）；无 SNI 注册者 → 同无头静默处理；菜单动作经注入 handler。
    parent_pid 非空 = `start --tray` 自有子网关形态：随网关生灭。"""
    return 0
