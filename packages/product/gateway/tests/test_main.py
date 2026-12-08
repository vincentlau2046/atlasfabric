# 进程入口契约（终审修复）：0.1.x 本机产品——admin API 无鉴权，非回环 host 拒绝启动。
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from atlasfabric_gateway import config
from atlasfabric_gateway.__main__ import _is_loopback_host, main


class LoopbackGuardTest(unittest.TestCase):
    def test_is_loopback_host_accepts_loopback_forms(self):
        for host in ("127.0.0.1", "localhost", "::1", "127.8.8.8"):
            self.assertTrue(_is_loopback_host(host), host)

    def test_is_loopback_host_rejects_non_loopback(self):
        for host in ("0.0.0.0", "192.168.1.5", "example.com", ""):
            self.assertFalse(_is_loopback_host(host), host)

    def test_is_loopback_host_rejects_prefix_trap(self):
        # 终审 C4：startswith("127.") 前缀陷阱——域名以 127. 开头不是回环
        for host in ("127.0.0.1.evil.com", "1271.2.3.4"):
            self.assertFalse(_is_loopback_host(host), host)

    def test_main_rejects_non_loopback_host_with_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc = main(["--host", "0.0.0.0", "--root", tmp, "--port", "19211"])
        self.assertEqual(rc, 2)
        # 拒绝路径不得动锁/端口：root 目录虽可建，但不应有 gateway.lock
        # （main 在 host 校验时即返回，未走 acquire）——这里仅验证退出码语义。

    def test_load_root_runs_under_lock(self):
        # 安全评审 #10：凭据迁移（load_root 内 A1/A2 自动迁移）必须在独占锁内
        # 执行——并发启动时迁移不得在锁外改写 config 域；config 坏退出前释放锁。
        with tempfile.TemporaryDirectory() as tmp:
            seen = {}

            def spying(root):
                seen["lock"] = (Path(tmp) / "gateway.lock").exists()
                raise config.ConfigError("stop-before-server")

            with unittest.mock.patch("atlasfabric_gateway.config.load_root", spying):
                rc = main(["--host", "127.0.0.1", "--root", tmp, "--port", "19217"])
            self.assertEqual(rc, 2)
            self.assertTrue(seen["lock"])  # 迁移时锁已在手
            self.assertFalse((Path(tmp) / "gateway.lock").exists())  # 退出前释放


if __name__ == "__main__":
    unittest.main()
