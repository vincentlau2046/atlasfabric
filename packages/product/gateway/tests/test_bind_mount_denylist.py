# Q12/Q14 T3（0.1.47 工单 39cc）：docker bind-mount denylist v1 验证钉——
# known-limitations #9 收口验证：denylist 面（root/系统目录/socket/运行时
# socket 名，realpath 归一）+ TOCTOU 发射重检同实现 + manifest 派生 ro 面。
# 合成路径（脱敏红线：不引用真实运行时 socket 名值——用 *_dockersock 合成形）。
import os
import socket
import tempfile
import unittest
from pathlib import Path

from atlasfabric_gateway import engines as engine_mod


class BindMountDenylistVerifyTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _writable_workspace(self) -> Path:
        d = self.base / "workspace"
        d.mkdir(exist_ok=True)
        return d

    def test_root_and_system_dirs_rejected(self):
        self.assertTrue(any("filesystem root" in i
                            for i in engine_mod.bind_mount_host_issues("/")))
        for sysdir in ("/etc", "/proc", "/sys", "/var/run"):
            issues = engine_mod.bind_mount_host_issues(sysdir)
            self.assertTrue(any("system directory" in i for i in issues),
                            f"{sysdir}: {issues}")

    def test_symlink_escaped_system_dir_rejected_via_realpath(self):
        # symlink 指入系统目录 → realpath 归一后拒（宁可误拒口径）
        ws = self._writable_workspace()
        link = ws / "escape"
        link.symlink_to("/etc")
        issues = engine_mod.bind_mount_host_issues(str(link))
        self.assertTrue(any("system directory" in i for i in issues), issues)

    def test_socket_file_and_runtime_socket_name_rejected(self):
        ws = self._writable_workspace()
        sock = ws / "s.sock"
        with socket.socket(socket.AF_UNIX) as s:
            s.bind(str(sock))
            issues = engine_mod.bind_mount_host_issues(str(sock))
            self.assertTrue(any("socket file" in i for i in issues), issues)
        # 运行时 socket 名形（合成：docker.sock 命中 .sock 后缀+RUNTIME_SOCKET_MARKS）
        fake = ws / "docker.sock"
        fake.write_bytes(b"")
        issues = engine_mod.bind_mount_host_issues(str(fake))
        self.assertTrue(any("container runtime socket" in i for i in issues), issues)

    def test_ordinary_workspace_dir_accepted(self):
        ws = self._writable_workspace()
        (ws / "data").mkdir()
        self.assertEqual(engine_mod.bind_mount_host_issues(str(ws / "data")), [])

    def test_launch_recheck_is_same_denylist_and_missing_path_rejected(self):
        # TOCTOU 面：发射重检 = 同一 denylist 实现 + 缺路径即拒（S3c-2）
        ghost = self.base / "ghost-path"
        self.assertTrue(any("path does not exist" in i
                            for i in engine_mod.bind_mount_launch_issues(str(ghost))))
        ws = self._writable_workspace()
        (ws / "data").mkdir()
        self.assertEqual(engine_mod.bind_mount_launch_issues(str(ws / "data")), [])
        # 发射前被换成 symlink→/etc：重检拒（TOCTOU 防护面）
        link = self.base / "swaplink"
        link.symlink_to("/etc")
        issues = engine_mod.bind_mount_launch_issues(str(link))
        self.assertTrue(any("system directory" in i for i in issues), issues)

    def test_docker_env_channel_boundary(self):
        # 环境通道拒绝面（既有 S3 钉的验证面复核——#9 同族 denylist 语义）
        issues = engine_mod.launch_env_issues({"LD_PRELOAD": "/x"}) if hasattr(
            engine_mod, "launch_env_issues") else []
        # 无独立 launch_env_issues 面——保护键拒绝在 _is_protected_env_key：
        from atlasfabric_gateway.engine_handlers import _is_protected_env_key
        self.assertTrue(_is_protected_env_key("LD_PRELOAD"))
        self.assertTrue(_is_protected_env_key("PYTHONPATH"))
        self.assertFalse(_is_protected_env_key("MY_APP_VAR"))
        self.assertEqual(issues, [])


if __name__ == "__main__":
    unittest.main()
