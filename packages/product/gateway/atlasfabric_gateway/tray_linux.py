# 块12 O6 S2：Linux SNI 托盘——Python stdlib + `gdbus` 子进程驱动
# StatusNotifierItem（零新 Python 依赖，R-O6-2）。
#
# 失败语义（R-O6-2）：无头环境/无 SNI 注册者 = 静默 exit 0（绝不阻塞网关）；
# gdbus 缺失 = fail-visible（stderr 提示，退出码 1，不炸）；菜单动作回调经
# 注入 handler（真实动作接线 = S3 darwin 助手/评审裁定——gdbus CLI 无
# 对象导出能力，事件接收面见 ledger 实现记录的设计冲突项）。
#
# 命令序列形态（FakeGdbus 断言面，tests/test_block12_s2_tray_linux.py）：
#   ① 探测  gdbus call --session --dest org.freedesktop.DBus
#           --object-path /org/freedesktop/DBus
#           --method org.freedesktop.DBus.NameHasOwner org.kde.StatusNotifierWatcher
#   ② 注册  gdbus call --session --dest org.kde.StatusNotifierWatcher
#           --object-path /StatusNotifierWatcher
#           --method org.kde.StatusNotifierWatcher.RegisterStatusNotifierItem
#           org.atlasfabric.Tray
#   ③ 图标  gdbus call --session --dest org.atlasfabric.Tray
#           --object-path /StatusNotifierItem
#           --method org.freedesktop.DBus.Properties.Set
#           org.kde.StatusNotifierItem IconName '<icon>'
# （S3 darwin 助手接口对齐参考：探测→注册→三态图标推送 + 菜单动作回调。）
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Mapping

from . import locking, tray_state

# ---------- 常量 ----------

GDBUS = "gdbus"
BUS_DEST = "org.freedesktop.DBus"
BUS_PATH = "/org/freedesktop/DBus"
WATCHER_DEST = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
ITEM_PATH = "/StatusNotifierItem"
ITEM_IFACE = "org.kde.StatusNotifierItem"
PROPS_IFACE = "org.freedesktop.DBus.Properties"
# SNI item 的自有 bus 名（宿主经此寻址 item 对象）。
ITEM_BUS_NAME = "org.atlasfabric.Tray"

# 三态图标名（freedesktop 主题图标名约定；键 = tray_state 三态常量同源）。
ICON_RUNNING = "atlasfabric-tray-running"
ICON_DEGRADED = "atlasfabric-tray-degraded"
ICON_STOPPED = "atlasfabric-tray-stopped"
STATE_ICONS = {
    tray_state.STATE_RUNNING: ICON_RUNNING,
    tray_state.STATE_DEGRADED: ICON_DEGRADED,
    tray_state.STATE_STOPPED: ICON_STOPPED,
}

# ---------- 菜单模型（R-O6-3 控制权分型） ----------

# owned=True：`start --tray` 自有子网关——全控六项。
MENU_OWNED = (
    (1, "打开 WebUI", "open_webui"),
    (2, "复制 API 基址", "copy_api_base"),
    (3, "启动", "start_gateway"),
    (4, "停止", "stop_gateway"),
    (5, "重启", "restart_gateway"),
    (6, "退出托盘（不杀网关）", "quit_tray"),
)
# owned=False：独立 tray 只读分型——A08 红线：不控制非自有网关
# （启动/停止/重启不进菜单，而非置灰）。
MENU_READONLY = (
    (1, "打开 WebUI", "open_webui"),
    (2, "复制 API 基址", "copy_api_base"),
    (6, "退出托盘（不杀网关）", "quit_tray"),
)


def menu_layout(owned: bool) -> list[dict]:
    """dbusmenu 菜单模型：纯静态文案（不夹带 URL/密钥——R-O6-4 菜单永不
    展示密钥；id 为 dbusmenu item 稳定标识，action 为 handler 分派键）。"""
    items = MENU_OWNED if owned else MENU_READONLY
    return [{"id": item_id, "label": label, "action": action}
            for item_id, label, action in items]


def resolve_owned(parent_pid: int | None, owned: bool | None) -> bool:
    """控制权分型解析：--parent-pid（start --tray 子进程）⇒ 自有全控；
    独立 tray 缺省只读；显式 owned 覆盖（S3/S4 接线用）。"""
    if owned is not None:
        return bool(owned)
    return parent_pid is not None


def dispatch_action(handler, action: str, *, root: Path, port: int) -> int:
    """菜单动作 → 注入 handler 回调（动作体接线 = Bug C 修正批次）。

    handler: Mapping[str, Callable]（调用方以 root/port 闭包绑定上下文）；
    handler=None → 静默忽略（无动作面）；Mapping 在场而回调缺席 → stderr
    一行提示（fail-visible——M1 真机教训：静默 no-op 使「点了没反应」
    不可诊断）；回调异常就地收敛 + stderr 提示，不炸托盘。"""
    fn = handler.get(action) if isinstance(handler, Mapping) else None
    if fn is None:
        if isinstance(handler, Mapping):
            print(f"tray: 动作 {action} 未接线（no-op）",
                  file=sys.stderr, flush=True)
        return 0
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 — 动作面防御：托盘不因单个动作崩溃
        print(f"tray: 动作 {action} 执行失败：{exc}",
              file=sys.stderr, flush=True)
        return 0
    return 0


# ---------- gdbus 命令序列构建（纯函数，FakeGdbus 断言面） ----------

def cmd_name_has_owner() -> list[str]:
    """探测 SNI 注册者是否在场（org.kde.StatusNotifierWatcher，spec 正名）。"""
    return [GDBUS, "call", "--session",
            "--dest", BUS_DEST, "--object-path", BUS_PATH,
            "--method", f"{BUS_DEST}.NameHasOwner", WATCHER_DEST]


def cmd_register_item() -> list[str]:
    """向 watcher 注册本 item（bus 名寻址，item 对象路径 /StatusNotifierItem）。"""
    return [GDBUS, "call", "--session",
            "--dest", WATCHER_DEST, "--object-path", WATCHER_PATH,
            "--method", f"{WATCHER_DEST}.RegisterStatusNotifierItem",
            ITEM_BUS_NAME]


def cmd_set_icon(icon: str) -> list[str]:
    """三态图标推送（自持 item 名上设 IconName 属性；值为 GVariant 文本形）。"""
    return [GDBUS, "call", "--session",
            "--dest", ITEM_BUS_NAME, "--object-path", ITEM_PATH,
            "--method", f"{PROPS_IFACE}.Set", ITEM_IFACE, "IconName",
            f"'{icon}'"]


# ---------- runner（子进程交互唯一通道，测试 FakeGdbus 注入） ----------

def _default_runner(argv: list[str]):
    """缺省 runner：subprocess.run（文本捕获；二进制缺失抛 FileNotFoundError）。
    超时有界（gdbus 回环调用应秒回；挂死不让托盘僵死）。"""
    return subprocess.run(argv, capture_output=True, text=True, timeout=10)


def _fail_visible(message: str) -> None:
    print(json.dumps({"error": "tray_unavailable", "detail": message},
                     ensure_ascii=False), file=sys.stderr, flush=True)


def _out_true(stdout: str) -> bool:
    return "(true" in (stdout or "")


def is_headless(env: Mapping[str, str] | None = None, *,
                platform: str | None = None) -> bool:
    """R-O6-2：无 DISPLAY 且无 WAYLAND_DISPLAY → 无头环境（静默跳过）。

    darwin 豁免（M1 真机缺陷修正，2026-12-13）：macOS Aqua 恒有菜单栏，
    永不设 DISPLAY/WAYLAND_DISPLAY（X11/Wayland 会话概念）——按 Linux 口径
    判无头会使 darwin 托盘伴侣在 `tray`/`start --tray` 前门静默 exit 0
    （0.1.24 真机实证：托盘图标不可现，helper 制品与运行时链均完好）。
    darwin 一律不判无头；图形面可用性由 helper 在场性与降级/fail-visible
    路径兜底（tray_helper.run 平台归一）。platform 显式注入供测试
    （同 tray_helper.run 惯例），缺省读 sys.platform。
    """
    if (platform if platform is not None else sys.platform) == "darwin":
        return False
    env = os.environ if env is None else env
    return not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))


# ---------- 主循环 ----------

def run(*, root: Path, port: int, parent_pid: int | None = None,
        runner: Callable | None = None, env: Mapping[str, str] | None = None,
        state_poller: Callable[[], str] | None = None,
        sleep: Callable[[float], None] | None = None,
        max_ticks: int | None = None, handler=None, owned: bool | None = None,
        pid_alive: Callable[[int], bool] | None = None,
        scheduler: "tray_state.PollScheduler | None" = None) -> int:
    """托盘主循环：探测 → 注册 → 三态图标轮询推送（菜单动作经 handler）。

    退出码：0=正常/无头静默跳过/无 SNI 注册者；1=gdbus 缺失（fail-visible）。
    parent_pid 非空 = `start --tray` 自有子网关形态：父进程消失即退出
    （随网关生灭）——父检查位于每拍顶部先于轮询，单次轮询受字节预算+
    deadline 有界（S4b-3），父进程死亡最迟一拍内检出、不被停滞轮询拖延。
    state_poller 缺省 = tray_state.make_state_poller（S4 实时轮询面：
    /api/status + /admin/pools/status 三态映射；S4b-1 起状态读面零凭据）；
    节拍 = PollScheduler（5s 基值、连续失败翻倍封顶 60s；
    自有子网关形态父进程探测保持 5s 节拍不被退避放大）；状态器异常按
    「已停止」保守处理（不炸）。"""
    env = os.environ if env is None else env
    runner = runner if runner is not None else _default_runner
    if is_headless(env):
        return 0

    # ① 探测 SNI 注册者：缺席/不可达 → 同无头静默处理（R-O6-2）
    try:
        proc = runner(cmd_name_has_owner())
    except FileNotFoundError:
        _fail_visible("gdbus 不在 PATH（glib2 桌面标准件）——托盘伴侣不可用"
                      "（fail-visible，不影响网关）")
        return 1
    if proc.returncode != 0 or not _out_true(proc.stdout):
        return 0

    # ② 注册 item：失败（无宿主接 item）→ 同无头静默处理
    try:
        proc = runner(cmd_register_item())
    except FileNotFoundError:
        _fail_visible("gdbus 不在 PATH（glib2 桌面标准件）——托盘伴侣不可用"
                      "（fail-visible，不影响网关）")
        return 1
    if proc.returncode != 0:
        return 0

    owned = resolve_owned(parent_pid, owned)  # noqa: F841 — 菜单分型锚点（动作接线 S3）
    pid_alive = pid_alive if pid_alive is not None else locking._pid_alive
    sleep_fn = sleep if sleep is not None else time.sleep
    poll = state_poller if state_poller is not None else \
        tray_state.make_state_poller(root, port)
    sched = scheduler if scheduler is not None else tray_state.PollScheduler()

    last_icon: str | None = None
    tick = 0
    while max_ticks is None or tick < max_ticks:
        tick += 1
        # 随网关生灭：父网关进程消失即静默退出（先于轮询，孤儿窗口 ≤ 一拍）
        if parent_pid is not None and not pid_alive(parent_pid):
            return 0
        try:
            state = poll()
        except Exception:  # noqa: BLE001 — 状态面防御：异常按「已停止」保守处理
            state = None
        icon = STATE_ICONS.get(state, ICON_STOPPED)
        if icon != last_icon:
            try:
                proc = runner(cmd_set_icon(icon))
            except FileNotFoundError:
                _fail_visible("gdbus 不在 PATH（glib2 桌面标准件）——托盘伴侣"
                              "不可用（fail-visible，不影响网关）")
                return 1
            if proc.returncode == 0:
                last_icon = icon  # 更新失败不落账：下一拍重试
        interval = sched.next_interval(state != tray_state.STATE_STOPPED)
        if parent_pid is not None:
            # 自有子网关形态：父进程存活探测保持基值节拍（退避不放大孤儿窗口）
            interval = min(interval, tray_state.POLL_INTERVAL_S)
        sleep_fn(interval)
    return 0
