# 块12 O6 S2：Linux SNI 托盘（tray_linux.py）——gdbus 子进程驱动
# StatusNotifierItem。FakeGdbus 命令序列断言（S3 darwin 接口对齐参考）、
# 三态图标切换、无头静默跳过（R-O6-2）、gdbus 缺失 fail-visible、
# SNI 注册失败降级、菜单控制权分型（R-O6-3/A08）与 handler 分派。
import io
import contextlib
import unittest
from types import SimpleNamespace

from atlasfabric_gateway import tray_linux


def _proc(returncode=0, stdout="", stderr=""):
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


class FakeGdbus:
    """可注入 runner：记录每次 argv，按脚本（argv 子串 → 结果）回放。"""

    def __init__(self, script=None):
        self.calls = []
        self.script = list(script or [])

    def __call__(self, argv):
        self.calls.append(list(argv))
        joined = " ".join(argv)
        for needle, result in self.script:
            if needle in joined:
                if isinstance(result, Exception):
                    raise result
                return result
        return _proc(0, "(true,)", "")

    def calls_matching(self, needle):
        return [c for c in self.calls if needle in " ".join(c)]


def _run(**kw):
    """run() 带 stderr/stdout 捕获，返回 (code, out, err)。"""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = tray_linux.run(**kw)
    return code, out.getvalue(), err.getvalue()


# 驱动循环有限轮次：sleep 注入为记录器，max_ticks 截断。
_NO_SLEEP = lambda _s: None  # noqa: E731


class HeadlessSkipTest(unittest.TestCase):
    def test_headless_silent_skip(self):
        # R-O6-2：无 DISPLAY 且无 WAYLAND_DISPLAY → 静默 exit 0，零 gdbus 调用
        # 平台纪律（#121）：本测钉 Linux 无头语义——显式注入 linux，darwin 上
        # 不挂死（darwin 豁免语义由 test_darwin_platform_never_headless 钉）。
        with unittest.mock.patch("atlasfabric_gateway.tray_linux.sys.platform",
                                 "linux"):
            fake = FakeGdbus()
            code, out, err = _run(root="/tmp/x", port=9200, runner=fake, env={})
        self.assertEqual(code, 0)
        self.assertEqual(fake.calls, [])
        self.assertEqual(out, "")
        self.assertEqual(err, "")

    def test_wayland_only_not_headless(self):
        fake = FakeGdbus(script=[("NameHasOwner", _proc(0, "(false,)", ""))])
        code, _, _ = _run(root="/tmp/x", port=9200, runner=fake,
                          env={"WAYLAND_DISPLAY": "wayland-0"}, max_ticks=0)
        self.assertEqual(code, 0)
        self.assertEqual(len(fake.calls), 1)  # 进到了 watcher 探测

    def test_darwin_platform_never_headless(self):
        # M1 真机缺陷修正（2026-12-13）：macOS Aqua 恒有菜单栏，永不设
        # DISPLAY/WAYLAND_DISPLAY（X11/Wayland 会话概念）——不得按 Linux
        # 口径判无头（否则 darwin 托盘前门静默 exit 0、图标不可现）。
        # platform 显式注入（同 tray_helper.run 惯例）；Linux 口径由上测钉。
        self.assertFalse(tray_linux.is_headless({}, platform="darwin"))
        self.assertFalse(tray_linux.is_headless(platform="darwin"))


class GdbusMissingTest(unittest.TestCase):
    def test_gdbus_missing_fail_visible(self):
        # gdbus 不在 PATH（FileNotFoundError）→ fail-visible 提示、退出码 1、不炸
        fake = FakeGdbus(script=[("NameHasOwner", FileNotFoundError("gdbus"))])
        code, out, err = _run(root="/tmp/x", port=9200, runner=fake,
                              env={"DISPLAY": ":0"})
        self.assertEqual(code, 1)
        self.assertIn("gdbus", err)
        self.assertEqual(out, "")


class WatcherProbeTest(unittest.TestCase):
    def test_watcher_absent_silent_degrade(self):
        # 无 SNI 注册者（NameHasOwner=false）→ 同无头处理：静默 exit 0、不注册
        fake = FakeGdbus(script=[("NameHasOwner", _proc(0, "(false,)", ""))])
        code, out, err = _run(root="/tmp/x", port=9200, runner=fake,
                              env={"DISPLAY": ":0"})
        self.assertEqual(code, 0)
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(out, "")
        self.assertEqual(err, "")

    def test_watcher_probe_error_silent_degrade(self):
        # session bus 不可达（call 失败）→ 同无头静默处理
        fake = FakeGdbus(script=[("NameHasOwner", _proc(1, "", "no session bus"))])
        code, _, _ = _run(root="/tmp/x", port=9200, runner=fake,
                          env={"DISPLAY": ":0"})
        self.assertEqual(code, 0)
        self.assertEqual(len(fake.calls), 1)

    def test_register_failure_silent_degrade(self):
        # SNI 注册失败（watcher 拒绝/无宿主接 item）→ 同无头处理
        fake = FakeGdbus(script=[("RegisterStatusNotifierItem",
                                  _proc(1, "", "no host"))])
        code, _, _ = _run(root="/tmp/x", port=9200, runner=fake,
                          env={"DISPLAY": ":0"})
        self.assertEqual(code, 0)
        self.assertEqual(len(fake.calls), 2)  # 探测 + 注册，无图标更新


class CommandSequenceTest(unittest.TestCase):
    """gdbus 命令序列形态——S3 darwin 助手接口对齐参考（等价语义面）。"""

    def test_probe_then_register_sequence(self):
        fake = FakeGdbus()
        code, _, _ = _run(root="/tmp/x", port=9200, runner=fake,
                          env={"DISPLAY": ":0"}, max_ticks=0)
        self.assertEqual(code, 0)
        self.assertEqual(fake.calls, [
            ["gdbus", "call", "--session",
             "--dest", "org.freedesktop.DBus",
             "--object-path", "/org/freedesktop/DBus",
             "--method", "org.freedesktop.DBus.NameHasOwner",
             "org.kde.StatusNotifierWatcher"],
            ["gdbus", "call", "--session",
             "--dest", "org.kde.StatusNotifierWatcher",
             "--object-path", "/StatusNotifierWatcher",
             "--method", "org.kde.StatusNotifierWatcher.RegisterStatusNotifierItem",
             "org.atlasfabric.Tray"],
        ])

    def test_icon_set_command_shape(self):
        fake = FakeGdbus()
        tray_linux.run(root="/tmp/x", port=9200, runner=fake,
                       env={"DISPLAY": ":0"}, max_ticks=1, sleep=_NO_SLEEP,
                       state_poller=lambda: "running")
        sets = fake.calls_matching("Properties.Set")
        self.assertEqual(len(sets), 1)
        self.assertEqual(sets[0], [
            "gdbus", "call", "--session",
            "--dest", "org.atlasfabric.Tray",
            "--object-path", "/StatusNotifierItem",
            "--method", "org.freedesktop.DBus.Properties.Set",
            "org.kde.StatusNotifierItem", "IconName",
            "'atlasfabric-tray-running'"])


class IconThreeStateTest(unittest.TestCase):
    def _run_states(self, states):
        fake = FakeGdbus()
        seq = iter(states)
        code, _, _ = _run(root="/tmp/x", port=9200, runner=fake,
                          env={"DISPLAY": ":0"}, max_ticks=len(states),
                          sleep=_NO_SLEEP,
                          state_poller=lambda: next(seq))
        self.assertEqual(code, 0)
        icons = [c[-1].strip("'") for c in fake.calls_matching("Properties.Set")]
        return icons

    def test_three_state_icon_switching(self):
        # 三态图标名按状态切换（running/degraded/stopped）
        self.assertEqual(self._run_states(["running", "degraded", "stopped"]),
                         ["atlasfabric-tray-running",
                          "atlasfabric-tray-degraded",
                          "atlasfabric-tray-stopped"])

    def test_same_state_no_reset(self):
        # 状态不变不重发图标更新（幂等去抖）
        self.assertEqual(self._run_states(["running", "running", "degraded"]),
                         ["atlasfabric-tray-running",
                          "atlasfabric-tray-degraded"])

    def test_unknown_state_falls_back_stopped(self):
        # 异常状态值/None 保守回落「已停止」图标（不炸；同图标去抖只发一次）
        self.assertEqual(self._run_states(["running", "bogus", None]),
                         ["atlasfabric-tray-running",
                          "atlasfabric-tray-stopped"])

    def test_poller_exception_treated_stopped(self):
        # 状态器抛异常（注入面防御）→ 按 stopped 处理，不炸
        def boom():
            raise RuntimeError("poller crash")
        fake = FakeGdbus()
        code, _, _ = _run(root="/tmp/x", port=9200, runner=fake,
                          env={"DISPLAY": ":0"}, max_ticks=1, sleep=_NO_SLEEP,
                          state_poller=boom)
        self.assertEqual(code, 0)
        icons = [c[-1].strip("'") for c in fake.calls_matching("Properties.Set")]
        self.assertEqual(icons, ["atlasfabric-tray-stopped"])


class MenuModelTest(unittest.TestCase):
    def test_owned_menu_full_control(self):
        # R-O6-3：start --tray 自有子网关 = 全控六项
        layout = tray_linux.menu_layout(owned=True)
        actions = [item["action"] for item in layout]
        self.assertEqual(actions, ["open_webui", "copy_api_base",
                                   "start_gateway", "stop_gateway",
                                   "restart_gateway", "quit_tray"])
        labels = [item["label"] for item in layout]
        self.assertIn("打开 WebUI", labels)
        self.assertIn("复制 API 基址", labels)
        self.assertIn("退出托盘", labels[-1])

    def test_readonly_menu_no_gateway_control(self):
        # A08/R-O6-3 红线：独立 tray 只读——菜单不含启动/停止/重启
        layout = tray_linux.menu_layout(owned=False)
        actions = [item["action"] for item in layout]
        self.assertEqual(actions, ["open_webui", "copy_api_base", "quit_tray"])
        self.assertNotIn("start_gateway", actions)
        self.assertNotIn("stop_gateway", actions)
        self.assertNotIn("restart_gateway", actions)

    def test_menu_labels_never_carry_urls_or_secrets(self):
        # 菜单模型为纯静态文案：不夹带 URL/密钥（密钥永不展示，R-O6-4）
        for owned in (True, False):
            for item in tray_linux.menu_layout(owned=owned):
                self.assertTrue(str(item["id"]).isdigit())
                self.assertTrue(item["label"])
                self.assertNotIn("sk-", item["label"])
                self.assertNotIn("http", item["label"].lower())


class DispatchActionTest(unittest.TestCase):
    def test_handler_receives_action(self):
        seen = []
        handler = {"open_webui": lambda: seen.append("open_webui")}
        code = tray_linux.dispatch_action(handler, "open_webui",
                                          root="/tmp/x", port=9200)
        self.assertEqual(code, 0)
        self.assertEqual(seen, ["open_webui"])

    def test_no_handler_silent(self):
        # handler=None（未接线模式，如旧路径）→ 静默忽略
        code = tray_linux.dispatch_action(None, "bogus_action",
                                          root="/tmp/x", port=9200)
        self.assertEqual(code, 0)

    def test_unwired_action_fail_visible(self):
        # Bug C 教训：静默 no-op 让「菜单点了没反应」不可诊断——Mapping 在场
        # 而回调缺席（如 start/restart 另账设计）→ stderr 一行提示，不炸
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = tray_linux.dispatch_action({"open_webui": lambda: None},
                                              "restart_gateway",
                                              root="/tmp/x", port=9200)
        self.assertEqual(code, 0)
        self.assertIn("restart_gateway", err.getvalue())

    def test_handler_exception_contained_fail_visible(self):
        # handler 抛异常不炸托盘（动作面防御）+ stderr 提示（fail-visible）
        def boom():
            raise RuntimeError("action failed")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = tray_linux.dispatch_action({"stop_gateway": boom},
                                              "stop_gateway",
                                              root="/tmp/x", port=9200)
        self.assertEqual(code, 0)
        self.assertIn("action failed", err.getvalue())


class OwnedModeTest(unittest.TestCase):
    def test_parent_pid_implies_owned(self):
        # R-O6-3：--parent-pid（start --tray 子进程）= 自有子网关全控分型
        self.assertTrue(tray_linux.resolve_owned(parent_pid=123, owned=None))
        self.assertFalse(tray_linux.resolve_owned(parent_pid=None, owned=None))
        self.assertTrue(tray_linux.resolve_owned(parent_pid=None, owned=True))

    def test_parent_death_exits_lifecycle_bound(self):
        # 随网关生灭：父进程消失 → 静默退出（先于任何轮询/图标更新）
        fake = FakeGdbus()
        polled = []

        def poller():
            polled.append(1)
            return "running"

        code, _, _ = _run(root="/tmp/x", port=9200, runner=fake,
                          env={"DISPLAY": ":0"}, parent_pid=999,
                          pid_alive=lambda pid: False, max_ticks=5,
                          sleep=_NO_SLEEP, state_poller=poller)
        self.assertEqual(code, 0)
        self.assertEqual(polled, [])
        self.assertEqual(fake.calls_matching("Properties.Set"), [])


if __name__ == "__main__":
    unittest.main()
