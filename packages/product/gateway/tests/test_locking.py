# 单写者锁契约（实施计划 Task 2）：O_EXCL、死进程接管、释放。
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from atlasfabric_gateway import locking


class LockingTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_acquire_write_release(self):
        h = locking.acquire(self.root, port=9185)
        try:
            data = json.loads((self.root / "gateway.lock").read_text())
            self.assertEqual(data["pid"], h.pid)
            self.assertEqual(data["port"], 9185)
            self.assertTrue(data["token"])
        finally:
            locking.release(h)
        self.assertFalse((self.root / "gateway.lock").exists())

    def test_second_acquire_refused_while_alive(self):
        h = locking.acquire(self.root, port=9185)
        try:
            with self.assertRaises(locking.LockBusy):
                locking.acquire(self.root, port=9185)
        finally:
            locking.release(h)

    def test_lock_takeover_after_dead_pid(self):
        # 造一个确定已死的 pid：起一个立即退出的子进程并 wait 收尸。
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        (self.root / "gateway.lock").write_text(
            json.dumps({"pid": p.pid, "token": "dead-token", "port": 1, "version": "0", "started_at": "x"}),
            encoding="utf-8",
        )
        h = locking.acquire(self.root, port=9185)  # 死锁可接管，不抛
        try:
            self.assertEqual(json.loads((self.root / "gateway.lock").read_text())["token"], h.token)
        finally:
            locking.release(h)


if __name__ == "__main__":
    unittest.main()
