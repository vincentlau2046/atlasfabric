# -*- coding: utf-8 -*-
"""块12 O6 S3：托盘助手后端（tray_helper）——JSON 行协议驱动双平台
helper（darwin Swift / linux libgio C 同协议）；缺席分平台降级
（linux → gdbus 骨架回退 tray_linux.run；darwin/其他 → 降级 no-op），
在场则协议循环（状态推送 / 事件排水 / 生命周期）。

注入面：popen（假助手装配）、helper_path、platform、scheduler、
state_poller、pid_alive、handler、max_ticks——全链无真依赖。
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from atlasfabric_gateway import tray_helper, tray_state

FAKE = str(Path(__file__).parent / "_fake_tray_helper.py")
REAL_POPEN = subprocess.Popen


def fake_popen(mode: str, action: str | None = None, sidecar: str = ""):
    """假助手装配：忽略 helper_path，以 CPython 跑 _fake_tray_helper.py。"""
    def _popen(argv, **kw):
        cmd = [sys.executable, FAKE, mode, sidecar]
        if action is not None:
            cmd.append(action)
        return REAL_POPEN(cmd, **kw)
    return _popen


def tiny_sched(interval=0.01):
    class _S:
        def next_interval(self, _healthy):
            return interval
    return _S()


class ResolveHelperPathTest(unittest.TestCase):
    def test_env_override_wins_when_executable(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "helper-x"
            p.write_text("#!/bin/sh\n")
            p.chmod(0o755)
            got = tray_helper.resolve_helper_path(
                {"ATLASFABRIC_TRAY_HELPER": str(p)})
            self.assertEqual(got, p)

    def test_env_override_nonexistent_degrades_to_none(self):
        self.assertIsNone(tray_helper.resolve_helper_path(
            {"ATLASFABRIC_TRAY_HELPER": "/nonexistent/helper"}))

    def test_default_location_absent_returns_none(self):
        # 仓内树（编译 PR 前）无 _native/af-tray-helper → None（缺席降级依据）
        self.assertIsNone(tray_helper.resolve_helper_path({}))


class FallbackDegradeTest(unittest.TestCase):
    def test_linux_absent_falls_back_to_gdbus_path(self):
        with mock.patch.object(tray_helper.tray_linux, "run",
                               return_value=7) as rec:
            rc = tray_helper.run(root=Path("/r"), port=1234, platform="linux",
                                 env={"ATLASFABRIC_TRAY_HELPER": "/no/h"},
                                 helper_path=None)
        self.assertEqual(rc, 7)
        self.assertEqual(rec.call_args.kwargs["root"], Path("/r"))
        self.assertEqual(rec.call_args.kwargs["port"], 1234)

    def test_darwin_absent_degrades_noop_json(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = tray_helper.run(root=Path("/r"), port=1, platform="darwin",
                                 env={"ATLASFABRIC_TRAY_HELPER": "/no/h"},
                                 helper_path=None)
        self.assertEqual(rc, 0)
        obj = json.loads(buf.getvalue())
        self.assertEqual(obj["ok"], True)
        self.assertIn("降级", obj["detail"])

    def test_other_platform_absent_degrades_noop(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = tray_helper.run(root=Path("/r"), port=1, platform="win32",
                                 env={"ATLASFABRIC_TRAY_HELPER": "/no/h"},
                                 helper_path=None)
        self.assertEqual(rc, 0)


class HelperLoopTest(unittest.TestCase):
    def _run(self, mode, action=None, *, handler=None, max_ticks=5,
             parent_pid=None, pid_alive=None, platform="linux"):
        with tempfile.TemporaryDirectory() as td:
            sidecar = str(Path(td) / "sidecar.jsonl")
            rc = tray_helper.run(
                root=Path("/r"), port=1234, platform=platform,
                helper_path="/fake/unused",
                popen=fake_popen(mode, action, sidecar),
                state_poller=lambda: "running", scheduler=tiny_sched(),
                max_ticks=max_ticks, handler=handler, parent_pid=parent_pid,
                pid_alive=pid_alive or (lambda pid: True))
            lines = []
            p = Path(sidecar)
            if p.exists():
                lines = [json.loads(x) for x in
                         p.read_text(encoding="utf-8").splitlines() if x.strip()]
            return rc, lines

    def test_state_push_shape_and_event_dispatch(self):
        seen = []
        rc, lines = self._run("emit", "open_webui",
                              handler={"open_webui": lambda: seen.append(1)})
        self.assertEqual(rc, 0)
        self.assertEqual(seen, [1])
        self.assertGreaterEqual(len(lines), 1)
        first = lines[0]
        self.assertEqual(first["v"], 1)
        self.assertEqual(first["type"], "state")
        self.assertEqual(first["state"], "running")
        self.assertIs(first["owned"], False)  # 独立 tray 只读分型
        self.assertTrue(first["menu"])        # 菜单模型随状态行推送

    def test_owned_typing_via_parent_pid(self):
        _rc, lines = self._run("silent", parent_pid=4242)
        self.assertTrue(all(x["owned"] is True for x in lines))

    def test_garbage_line_skipped_event_still_dispatched(self):
        seen = []
        rc, _ = self._run("garbage", "copy_api_base",
                          handler={"copy_api_base": lambda: seen.append(1)})
        self.assertEqual(rc, 0)
        self.assertEqual(seen, [1])

    def test_quit_tray_event_exits_cleanly(self):
        rc, _ = self._run("emit", "quit_tray", handler={})
        self.assertEqual(rc, 0)

    def test_helper_dies_midloop_fail_visible(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc, _ = self._run("die-now")
        self.assertEqual(rc, 1)
        obj = json.loads(err.getvalue().splitlines()[-1])
        self.assertEqual(obj["error"], "tray_unavailable")

    def test_parent_death_exits_before_poll(self):
        rc, lines = self._run("silent", parent_pid=999,
                              pid_alive=lambda pid: False)
        self.assertEqual(rc, 0)
        self.assertEqual(lines, [])  # 父检查先于轮询/推送

    def test_spawn_failure_fail_visible(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = tray_helper.run(
                root=Path("/r"), port=1, platform="linux",
                helper_path="/fake/unused",
                popen=lambda argv, **kw: (_ for _ in ()).throw(
                    OSError("cannot exec")),
                state_poller=lambda: "running", scheduler=tiny_sched(),
                max_ticks=3, handler={})
        self.assertEqual(rc, 1)
        self.assertIn("tray_unavailable", err.getvalue())


if __name__ == "__main__":
    unittest.main()
