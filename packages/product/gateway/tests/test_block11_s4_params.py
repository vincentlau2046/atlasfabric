# 块11 O5 缺口4（S4，R-O5-3）：engines spec 可选 params:{ctx_size,batch_size}
# 结构化校验（写路径 fail-closed，未知键拒）+ 启动器 launch.argv 模板占位符
# {ctx}/{batch_size} 替换（三态：有 params 有占位符→替换；有 params 无占位符
# →argv 原样；无 params→argv 原样逐字节不变——既有全量回归守护）。
import json
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from atlasfabric_gateway import engines as engine_mod
from atlasfabric_gateway.engines import EngineManager

from tests._harness import GatewayFixture
from tests.test_engine_manager import TempRoot, fresh_port
from tests.test_engine_manager import spec as engine_spec

STUB = str(Path(__file__).parent / "_stub_engine.py")


def call(url: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


class ParamsValidationTest(unittest.TestCase):
    """写路径校验（PUT /admin/engines → server._validate_engines 同一门）：
    params 可选；在场时结构化——ctx_size/batch_size 两键齐备、各为正 int
    （bool 拒）、未知键拒。缺省行为零改动。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _put(self, spec):
        return call(f"{self.gw.base_url}/admin/engines", "PUT",
                    {"expected_revision": 0, "engines": {"e1": spec}})

    def test_valid_params_accepted_and_persisted(self):
        s = engine_spec(fresh_port(),
                        params={"ctx_size": 8192, "batch_size": 256})
        code, out = self._put(s)
        self.assertEqual(code, 200, out)
        _, view = call(f"{self.gw.base_url}/admin/engines")
        self.assertEqual(view["engines"]["e1"]["params"],
                         {"ctx_size": 8192, "batch_size": 256})

    def test_absent_params_still_valid(self):
        code, out = self._put(engine_spec(fresh_port()))
        self.assertEqual(code, 200, out)

    def test_unknown_key_rejected(self):
        s = engine_spec(fresh_port(),
                        params={"ctx_size": 1, "batch_size": 1, "threads": 4})
        code, out = self._put(s)
        self.assertEqual((code, out["error"]), (400, "invalid_config"))
        self.assertTrue(any("params" in i for i in out["issues"]))

    def test_non_positive_and_non_int_rejected(self):
        for bad in (0, -1, "8192", True, 1.5, None):
            s = engine_spec(fresh_port(),
                            params={"ctx_size": bad, "batch_size": 8})
            code, out = self._put(s)
            self.assertEqual((code, out["error"]), (400, "invalid_config"),
                             bad)
            _, view = call(f"{self.gw.base_url}/admin/engines")
            self.assertNotIn("e1", view["engines"], bad)  # 400 不落半态

    def test_missing_key_rejected(self):
        s = engine_spec(fresh_port(), params={"ctx_size": 8})
        code, out = self._put(s)
        self.assertEqual((code, out["error"]), (400, "invalid_config"))

    def test_params_non_dict_rejected(self):
        s = engine_spec(fresh_port(), params=[8192, 256])
        code, out = self._put(s)
        self.assertEqual((code, out["error"]), (400, "invalid_config"))


class ResolveLaunchArgvTest(unittest.TestCase):
    """启动器占位符替换三态（纯函数面）。"""

    def test_params_with_placeholders_substituted(self):
        argv = ["llama-server", "-m", "x.gguf", "--ctx-size", "{ctx}",
                "--batch-size", "{batch_size}", "--port", "9001"]
        out = engine_mod.resolve_launch_argv(
            argv, {"ctx_size": 8192, "batch_size": 256})
        self.assertEqual(out, ["llama-server", "-m", "x.gguf", "--ctx-size",
                               "8192", "--batch-size", "256",
                               "--port", "9001"])
        self.assertEqual(argv[4], "{ctx}")  # 入参不被原地改写

    def test_params_without_placeholders_unchanged(self):
        argv = ["/bin/true", "--port", "9001"]
        out = engine_mod.resolve_launch_argv(
            argv, {"ctx_size": 8, "batch_size": 2})
        self.assertEqual(out, argv)

    def test_no_params_unchanged(self):
        argv = ["llama-server", "--ctx-size", "{ctx}"]
        self.assertEqual(engine_mod.resolve_launch_argv(argv, None), argv)
        self.assertEqual(
            engine_mod.resolve_launch_argv(
                argv, {"ctx_size": 8, "batch_size": 2}),
            ["llama-server", "--ctx-size", "8"])  # 仅 {ctx} 被替换


class LauncherSubstitutionIntegrationTest(unittest.TestCase):
    """start() 实发观测：stub 第 4 参须可 float() 解析——占位符未替换时
    float("{batch_size}") 立即崩 → StartFailed；替换后 healthy 正常启动。"""

    def test_start_substitutes_params_before_spawn(self):
        port = fresh_port()
        s = engine_spec(port,
                        argv=[sys.executable, STUB, str(port), "healthy",
                              "{batch_size}"],
                        params={"ctx_size": 8, "batch_size": 512})
        with TempRoot() as root:
            mgr = EngineManager(root)
            out = mgr.start("e1", s)
            self.assertEqual(out["status"], "started")
            self.assertEqual(out["health"], "healthy")
            mgr.stop("e1", s)

    def test_start_without_params_unchanged(self):
        port = fresh_port()
        s = engine_spec(port)  # 无 params：行为逐字节不变
        with TempRoot() as root:
            mgr = EngineManager(root)
            out = mgr.start("e1", s)
            self.assertEqual(out["status"], "started")
            mgr.stop("e1", s)


if __name__ == "__main__":
    unittest.main()
