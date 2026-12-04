# 控制台伺服契约（0.1.1 缺陷修复）：GET / 返回包内单文件控制台；缺失时 404 + 明确错误。
import json
import tempfile
import urllib.error
import urllib.request
import unittest
from pathlib import Path

from atlasfabric_gateway import config, server as server_mod


def raw_get(url: str):
    req = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.headers.get("Content-Type", ""), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type", ""), e.read()


class ConsoleServedTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def _start(self, console_path):
        import threading
        srv = server_mod.make_server(self.root, "127.0.0.1", 0, "t", None,
                                     console_path=console_path)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.addCleanup(t.join, 3)
        return f"http://127.0.0.1:{port}"

    def test_console_served_at_root(self):
        console = Path(self._tmp.name) / "console" / "index.html"
        console.parent.mkdir()
        console.write_text('<!doctype html><div id="root">atlas-console-marker</div>',
                           encoding="utf-8")
        base = self._start(console)
        code, ctype, body = raw_get(base + "/")
        self.assertEqual(code, 200)
        self.assertTrue(ctype.startswith("text/html"), ctype)
        self.assertIn(b"atlas-console-marker", body)

    def test_console_missing_returns_404_with_hint(self):
        base = self._start(Path(self._tmp.name) / "no-such" / "index.html")
        code, ctype, body = raw_get(base + "/")
        self.assertEqual(code, 404)
        out = json.loads(body)
        self.assertEqual(out["error"], "console_missing")
        self.assertIn("no-such", out["detail"])  # detail 须指名缺失的具体路径

    def test_other_paths_still_404(self):
        console = Path(self._tmp.name) / "c.html"
        console.write_text("x", encoding="utf-8")
        base = self._start(console)
        code, _, body = raw_get(base + "/nope.js")
        self.assertEqual(code, 404)
        self.assertEqual(json.loads(body)["error"], "not_found")


if __name__ == "__main__":
    unittest.main()
