# 块12 O6 S1：CLI 三入口（open / tray / start --tray）——参数解析、分派、
# 无头静默跳过（R-O6-2）、spawn 失败不炸网关。控制权分型 R-O6-3/A08：
# 独立 tray=只读分派；start --tray 子进程带 --parent-pid（随网关生灭）。
import contextlib
import io
import json
import os
import signal
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from atlasfabric_gateway.__main__ import main


def _run_main(argv, env=None):
    """main() 于 stdout 捕获下运行；env 给定时以 clear+patch 方式替换 os.environ。"""
    buf = io.StringIO()
    context = (unittest.mock.patch.dict(os.environ, env, clear=True)
               if env is not None else contextlib.nullcontext())
    with context, contextlib.redirect_stdout(buf):
        code = main(list(argv))
    return code, buf.getvalue()


class _FakeServer:
    def __init__(self):
        self.serve_calls = 0
        self.closed = 0

    def serve_forever(self):
        self.serve_calls += 1

    def server_close(self):
        self.closed += 1


class OpenCommandTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_open_explicit_port(self):
        with unittest.mock.patch("webbrowser.open", return_value=True) as wob:
            code, out = _run_main(["open", "--root", str(self.root),
                                   "--port", "9310"])
        self.assertEqual(code, 0)
        wob.assert_called_once_with("http://127.0.0.1:9310/")
        self.assertIn('"ok"', out)

    def test_open_prefers_running_lock_port(self):
        # 缺省端口解析与 connect 同参：root 运行态（gateway.lock pid 存活）> 缺省
        (self.root / "gateway.lock").write_text(
            json.dumps({"pid": os.getpid(), "port": 9311}), encoding="utf-8")
        with unittest.mock.patch("webbrowser.open", return_value=True) as wob:
            code, _ = _run_main(["open", "--root", str(self.root)])
        self.assertEqual(code, 0)
        wob.assert_called_once_with("http://127.0.0.1:9311/")

    def test_open_browser_failure_fail_visible(self):
        # webbrowser.open 失败（无浏览器/启动异常）→ 打印 URL fail-visible、退出码 1、不炸
        with unittest.mock.patch("webbrowser.open", return_value=False):
            code, out = _run_main(["open", "--root", str(self.root),
                                   "--port", "9312"])
        self.assertEqual(code, 1)
        self.assertIn("browser_open_failed", out)
        self.assertIn("http://127.0.0.1:9312/", out)

    def test_open_browser_exception_fail_visible(self):
        with unittest.mock.patch("webbrowser.open",
                                 side_effect=RuntimeError("no browser")):
            code, out = _run_main(["open", "--root", str(self.root),
                                   "--port", "9312"])
        self.assertEqual(code, 1)
        self.assertIn("browser_open_failed", out)
        self.assertIn("http://127.0.0.1:9312/", out)


class TrayCommandTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_headless_silent_skip(self):
        # R-O6-2：无 DISPLAY 且无 WAYLAND_DISPLAY → 静默 exit 0、零输出
        # 平台纪律（#121）：本测钉 Linux 无头语义——显式注入 linux（darwin
        # 门放行语义由 test_darwin_gate_reaches_backend 钉，彼测不会假绿）。
        with unittest.mock.patch(
                "atlasfabric_gateway.tray_linux.run",
                side_effect=AssertionError("无头环境不得进入托盘运行")), \
             unittest.mock.patch("atlasfabric_gateway.__main__.sys.platform",
                                 "linux"):
            code, out = _run_main(["tray", "--root", str(self.root)], env={})
        self.assertEqual(code, 0)
        self.assertEqual(out, "")

    def test_darwin_gate_reaches_backend(self):
        # M1 真机缺陷修正（2026-12-13）：darwin Aqua 永不设 DISPLAY——无头
        # 门不得按 Linux 口径静默跳过，前门须放行进 tray_helper.run 分派
        # （0.1.24 真机实证：tray 于 macOS 静默 exit 0、托盘图标不可现）。
        with unittest.mock.patch.dict(os.environ, {}, clear=True), \
             unittest.mock.patch("atlasfabric_gateway.__main__.sys.platform",
                                 "darwin"), \
             unittest.mock.patch("atlasfabric_gateway.tray_helper.run",
                                 return_value=0) as trun:
            code, _ = _run_main(["tray", "--root", str(self.root)])
        self.assertEqual(code, 0)
        trun.assert_called_once()

    def test_dispatch_to_tray_backend(self):
        # S3 归一：__main__ 分派 tray_helper.run（平台回退/降级在后端内部，
        # 由 test_block12_s3_tray_helper.py 钉）
        with unittest.mock.patch.dict(os.environ, {"DISPLAY": ":0"},
                                      clear=True), \
             unittest.mock.patch("atlasfabric_gateway.tray_helper.run",
                                 return_value=7) as trun:
            code, _ = _run_main(["tray", "--root", str(self.root),
                                 "--port", "9313"])
        self.assertEqual(code, 7)
        self.assertEqual(
            set(trun.call_args.kwargs), {"root", "port", "parent_pid", "handler"})
        handler = trun.call_args.kwargs["handler"]
        # Bug C 修正（M1 真机 0.1.24 实证：动作体未接线、点击零响应）：
        # _cmd_tray 必须传入动作 handler（只读对 + owned 停止项）
        self.assertEqual(
            set(handler), {"open_webui", "copy_api_base", "stop_gateway"})

    def test_dispatch_parent_pid_passthrough(self):
        with unittest.mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"},
                                      clear=True), \
             unittest.mock.patch("atlasfabric_gateway.tray_helper.run",
                                 return_value=0) as trun:
            code, _ = _run_main(["tray", "--root", str(self.root),
                                 "--parent-pid", "4242"])
        self.assertEqual(code, 0)
        self.assertEqual(trun.call_args.kwargs["parent_pid"], 4242)
        self.assertEqual(trun.call_args.kwargs["port"], 9200)

    def test_non_linux_degrades_noop(self):
        # S3 归一后：非 linux 平台缺席降级 no-op 在 tray_helper.run 内部
        # （darwin/其他 → 降级 JSON，不进 linux 托盘回退）
        with unittest.mock.patch.dict(os.environ, {"DISPLAY": ":0"},
                                      clear=True), \
             unittest.mock.patch("atlasfabric_gateway.__main__.sys.platform",
                                 "darwin"), \
             unittest.mock.patch("atlasfabric_gateway.tray_linux.run") as trun:
            code, out = _run_main(["tray", "--root", str(self.root)])
        self.assertEqual(code, 0)
        trun.assert_not_called()
        self.assertIn("降级", out)


class TrayActionHandlersTest(unittest.TestCase):
    """Bug C 修正（M1 真机 0.1.24 实证：菜单动作体未接线、点击零响应）：
    动作体单元面——只读对（open_webui/copy_api_base）+ owned 停止项。
    start/restart_gateway 与「随网关生灭」的设计张力另账（未接线动作经
    dispatch_action stderr 提示，fail-visible）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _handlers(self, port=9200, parent_pid=None):
        from atlasfabric_gateway.__main__ import _make_tray_handlers
        return _make_tray_handlers(self.root, port=port,
                                   parent_pid=parent_pid)

    def test_open_webui_opens_console_url(self):
        # 与 `open` 命令同 URL 口径（网关根路径伺服控制台）
        with unittest.mock.patch(
                "atlasfabric_gateway.__main__.webbrowser.open",
                return_value=True) as wob:
            self._handlers(port=9313)["open_webui"]()
        wob.assert_called_once_with("http://127.0.0.1:9313/")

    def test_copy_api_base_writes_clipboard(self):
        # API 基址口径 = OpenAI 兼容面 http://127.0.0.1:<port>/v1
        # 平台注入（#121 纪律家族第三处，#124 M2）：钉 linux 语义——darwin 上
        # 该测不再走 pbcopy 分支假红
        with unittest.mock.patch.dict(os.environ, {}, clear=True), \
             unittest.mock.patch("sys.platform", "linux"), \
             unittest.mock.patch(
                 "atlasfabric_gateway.__main__.subprocess.run") as run_:
            self._handlers(port=9313)["copy_api_base"]()
        self.assertEqual(run_.call_args.args[0][0], "xclip")  # 无 WAYLAND → X11 件
        self.assertEqual(run_.call_args.kwargs["input"],
                         b"http://127.0.0.1:9313/v1")

    def test_stop_gateway_kills_parent(self):
        # owned 专属：SIGTERM 自有子网关（父进程），托盘随网关生灭自退；
        # kill 前经 ps 探针核目标命令行（评审 MINOR：PID 复用理论面）
        with unittest.mock.patch("atlasfabric_gateway.__main__.subprocess.run") as run_, \
             unittest.mock.patch("atlasfabric_gateway.__main__.os.kill") as kill_:
            run_.return_value = unittest.mock.Mock(
                stdout=b"python -m atlasfabric_gateway --root /r --port 9200")
            self._handlers(parent_pid=4242)["stop_gateway"]()
        kill_.assert_called_once_with(4242, signal.SIGTERM)

    def test_stop_gateway_skips_reused_pid(self):
        # 父死后 PID 复用（ps args 不含网关特征）→ 不杀，交随网关生灭自退
        with unittest.mock.patch("atlasfabric_gateway.__main__.subprocess.run") as run_, \
             unittest.mock.patch("atlasfabric_gateway.__main__.os.kill") as kill_:
            run_.return_value = unittest.mock.Mock(stdout=b"bash -c something-else")
            self._handlers(parent_pid=4242)["stop_gateway"]()
        kill_.assert_not_called()

    def test_stop_gateway_probe_failure_conservative(self):
        # 探测异常（ps 缺席/超时）→ 保守不杀
        with unittest.mock.patch("atlasfabric_gateway.__main__.subprocess.run",
                                 side_effect=OSError("no ps")), \
             unittest.mock.patch("atlasfabric_gateway.__main__.os.kill") as kill_:
            self._handlers(parent_pid=4242)["stop_gateway"]()
        kill_.assert_not_called()

    def test_stop_gateway_noop_without_parent(self):
        # A08 红线防御：独立 tray（parent_pid=None）不得杀任何进程、不发探针
        with unittest.mock.patch("atlasfabric_gateway.__main__.subprocess.run") as run_, \
             unittest.mock.patch("atlasfabric_gateway.__main__.os.kill") as kill_:
            self._handlers(parent_pid=None)["stop_gateway"]()
        kill_.assert_not_called()
        run_.assert_not_called()


class StartTrayTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _start(self, extra):
        fake = _FakeServer()
        with unittest.mock.patch("atlasfabric_gateway.server.make_server",
                                 return_value=fake):
            code, out = _run_main(["start", "--root", str(self.root),
                                   "--port", "9315", *extra])
        return code, out, fake

    def test_start_tray_spawns_companion(self):
        with unittest.mock.patch(
                "atlasfabric_gateway.__main__.subprocess.Popen") as popen:
            code, out, fake = self._start(["--tray"])
        self.assertEqual(code, 0)
        self.assertEqual(fake.serve_calls, 1)
        popen.assert_called_once()
        argv = popen.call_args.args[0]
        # 托盘子进程：同解释器 -m 入口 + root/port 回传 + --parent-pid（随网关生灭）
        self.assertEqual(argv[:4],
                         [sys.executable, "-m", "atlasfabric_gateway", "tray"])
        self.assertIn(str(self.root), argv)
        self.assertIn("9315", argv)
        self.assertIn(str(os.getpid()), argv)

    def test_start_tray_spawn_failure_not_fatal(self):
        # spawn 失败仅记日志，网关照常伺服（R-O6-2：绝不阻塞网关启动）
        with unittest.mock.patch(
                "atlasfabric_gateway.__main__.subprocess.Popen",
                side_effect=OSError("spawn boom")):
            code, out, fake = self._start(["--tray"])
        self.assertEqual(code, 0)
        self.assertEqual(fake.serve_calls, 1)
        self.assertIn("tray_spawn_failed", out)

    def test_start_without_tray_no_spawn(self):
        with unittest.mock.patch(
                "atlasfabric_gateway.__main__.subprocess.Popen") as popen:
            code, _, fake = self._start([])
        self.assertEqual(code, 0)
        self.assertEqual(fake.serve_calls, 1)
        popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
