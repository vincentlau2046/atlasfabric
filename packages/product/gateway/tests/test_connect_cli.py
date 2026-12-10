# 块8 O2 S4（#92 §2.2.1/D3④）：只读 `atlasfabric connect <claude-code|codex|openai>`
# 接入片段 CLI——三片段形态、运行态端口/模型缺省派生、脱敏占位符、--json 结构面，
# 以及只读铁律回归钉（运行前后 HOME 快照不变、零写盘）。
import contextlib
import io
import json
import os
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from atlasfabric_gateway import cloud as cloud_mod
from atlasfabric_gateway import config, connect
from atlasfabric_gateway.__main__ import main
from tests._harness import seed_upstreams


def _run_cli(argv, root):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = connect.cmd_connect(list(argv), root)
    return code, buf.getvalue()


def _snapshot(base: Path) -> set:
    """相对路径全量快照（目录+文件+符号链接一视同仁）。"""
    return {str(p.relative_to(base)) for p in base.rglob("*")}


class ConnectSnippetTest(unittest.TestCase):
    """三目标片段形态（缺省 root：无锁无配置 → 缺省端口 + 无模型派生）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name) / "home"
        self.root = self.home / ".atlasfabric"  # root 置于 HOME 内，快照一并覆盖
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_claude_code_env_and_settings_snippet(self):
        code, out = _run_cli(["claude-code"], self.root)
        self.assertEqual(code, 0)
        # env 形：ANTHROPIC_BASE_URL 指网关根（Anthropic SDK 自拼 /v1/messages）、
        # token 占位符（真实 key 永不出场）
        self.assertIn('export ANTHROPIC_BASE_URL="http://127.0.0.1:9200"', out)
        self.assertIn('export ANTHROPIC_AUTH_TOKEN="<your-gateway-key>"', out)
        # settings.json 片段（env 块形态）在输出里、且说明只打印不写盘
        self.assertIn('"env"', out)
        self.assertIn('ANTHROPIC_BASE_URL', out)
        self.assertIn('ANTHROPIC_AUTH_TOKEN', out)
        self.assertIn("手工并入", out)
        # 无模型可派生：不冒 ANTHROPIC_MODEL（避免可复制即坏的占位模型）
        self.assertNotIn("ANTHROPIC_MODEL", out)
        # 占位 key 恰是片段里的凭据值：不得出现任何 sk- 形真实 key
        self.assertNotIn("sk-", out)

    def test_claude_code_running_lock_port_and_engine_model(self):
        lock = self.root / "gateway.lock"
        lock.write_text(json.dumps({"pid": os.getpid(), "port": 29311,
                                    "token": "t"}), encoding="utf-8")
        config.write_engines(self.root, {
            "e1": {"type": "vllm", "models": ["local-m1"], "port": 1}}, 0)
        code, out = _run_cli(["claude-code"], self.root)
        self.assertEqual(code, 0)
        self.assertIn("http://127.0.0.1:29311", out)
        self.assertNotIn("9200", out)
        self.assertIn('export ANTHROPIC_MODEL="local-m1"', out)
        # 只读钉：连接命令不得改写/删除运行态锁
        self.assertEqual(json.loads(lock.read_text(encoding="utf-8")),
                         {"pid": os.getpid(), "port": 29311, "token": "t"})

    def test_dead_lock_pid_falls_back_to_default_port(self):
        (self.root / "gateway.lock").write_text(
            json.dumps({"pid": 268435456, "port": 29999}), encoding="utf-8")
        code, out = _run_cli(["codex"], self.root)
        self.assertEqual(code, 0)
        self.assertIn("http://127.0.0.1:9200/v1", out)
        self.assertNotIn("29999", out)

    def test_garbage_lock_falls_back_to_default_port(self):
        (self.root / "gateway.lock").write_text("not-json", encoding="utf-8")
        code, out = _run_cli(["openai"], self.root)
        self.assertEqual(code, 0)
        self.assertIn("http://127.0.0.1:9200/v1", out)

    def test_base_url_override_wins_over_running_state(self):
        (self.root / "gateway.lock").write_text(
            json.dumps({"pid": os.getpid(), "port": 29311}), encoding="utf-8")
        code, out = _run_cli(["codex", "--base-url", "http://10.0.0.5:8000"],
                             self.root)
        self.assertEqual(code, 0)
        self.assertIn('base_url = "http://10.0.0.5:8000/v1"', out)
        self.assertNotIn("29311", out)

    def test_codex_snippet_config_toml_form(self):
        code, out = _run_cli(["codex"], self.root)
        self.assertEqual(code, 0)
        self.assertIn('export ATLASFABRIC_API_KEY="<your-gateway-key>"', out)
        self.assertIn('model_provider = "atlasfabric"', out)
        self.assertIn('base_url = "http://127.0.0.1:9200/v1"', out)
        self.assertIn('wire_api = "chat"', out)
        self.assertIn('env_key = "ATLASFABRIC_API_KEY"', out)
        self.assertIn("config.toml", out)

    def test_openai_snippet_env_and_sdk_form(self):
        code, out = _run_cli(["openai"], self.root)
        self.assertEqual(code, 0)
        self.assertIn('export ATLASFABRIC_BASE_URL="http://127.0.0.1:9200/v1"',
                      out)
        self.assertIn('export ATLASFABRIC_API_KEY="<your-gateway-key>"', out)
        self.assertIn("from openai import OpenAI", out)
        self.assertIn('os.environ["ATLASFABRIC_BASE_URL"]', out)
        self.assertIn('os.environ["ATLASFABRIC_API_KEY"]', out)

    def test_unknown_target_is_usage_error(self):
        with self.assertRaises(SystemExit) as cm:
            _run_cli(["nope"], self.root)
        self.assertEqual(cm.exception.code, 2)
        with self.assertRaises(SystemExit):
            _run_cli([], self.root)


class ConnectDefaultModelTest(unittest.TestCase):
    """--model 覆盖 > engines > profiles（default_route 优先）> cloud 启用模型。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def _model_of(self, target="claude-code"):
        code, out = _run_cli([target], self.root)
        self.assertEqual(code, 0)
        data = json.loads(_run_cli([target, "--json"], self.root)[1])
        return data["model"], out

    def test_engines_beat_profiles_beat_cloud(self):
        # 三源齐备：engines（声明序首个）胜
        config.write_engines(self.root, {
            "e1": {"type": "vllm", "models": ["local-m1"], "port": 1}}, 0)
        seed_upstreams(self.root, {
            "relay-a": {"base_url": "https://relay-a.example",
                        "api_key": "sk-x", "models": ["profile-m"]}})
        cloud_mod.write_cloud(self.root, {"providers": {
            "prov": {"enabled": True, "enabled_models": ["cloud-m"]}}}, 0)
        model, out = self._model_of()
        self.assertEqual(model, "local-m1")
        self.assertIn('export ANTHROPIC_MODEL="local-m1"', out)

        # 无 engines：profiles 胜
        config.write_engines(self.root, {}, 1)
        model, _ = self._model_of()
        self.assertEqual(model, "profile-m")

        # 无 engines、profile 全停用：cloud 启用模型胜
        cur = config.read_profiles(self.root)
        profs = {pid: dict(p, enabled=False) for pid, p in
                 cur["profiles"].items()}
        config.write_profiles(self.root, profs, cur["revision"])
        model, _ = self._model_of()
        self.assertEqual(model, "cloud-m")

    def test_default_route_profile_wins_over_plain_profile(self):
        seed_upstreams(self.root, {
            "a-relay": {"base_url": "https://a.example", "api_key": "sk-a",
                        "models": ["m-a"]},
            "b-relay": {"base_url": "https://b.example", "api_key": "sk-b",
                        "models": ["m-b"], "default_route": True}})
        model, _ = self._model_of()
        self.assertEqual(model, "m-b")

    def test_model_override_flag_wins_over_all_sources(self):
        config.write_engines(self.root, {
            "e1": {"type": "vllm", "models": ["local-m1"], "port": 1}}, 0)
        code, out = _run_cli(["openai", "--model", "my-m"], self.root)
        self.assertEqual(code, 0)
        self.assertIn('model="my-m"', out)
        data = json.loads(_run_cli(["openai", "--model", "my-m", "--json"],
                                   self.root)[1])
        self.assertEqual(data["model"], "my-m")

    def test_unresolved_model_omitted_from_claude_code_env(self):
        model, out = self._model_of()
        self.assertIsNone(model)
        self.assertNotIn("ANTHROPIC_MODEL", out)


class ConnectJsonFormTest(unittest.TestCase):
    """--json：stdout 恰为一个 JSON 文档（O5 控制台一键复制面数据源）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def _payload(self, argv):
        code, out = _run_cli(list(argv) + ["--json"], self.root)
        self.assertEqual(code, 0)
        return json.loads(out)  # 整段 stdout 必须可解析（无夹带散文）

    def test_json_shape_claude_code(self):
        data = self._payload(["claude-code"])
        self.assertEqual(data["target"], "claude-code")
        self.assertEqual(data["base_url"], "http://127.0.0.1:9200")
        self.assertEqual(data["endpoint_base"], "http://127.0.0.1:9200")
        self.assertIsNone(data["model"])
        self.assertEqual(data["env"], {
            "ANTHROPIC_BASE_URL": "http://127.0.0.1:9200",
            "ANTHROPIC_AUTH_TOKEN": "<your-gateway-key>"})
        self.assertTrue(data["blocks"])
        for block in data["blocks"]:
            self.assertEqual(set(block), {"title", "language", "content"})
        # env 形 + settings.json 两个可复制块
        languages = [b["language"] for b in data["blocks"]]
        self.assertIn("bash", languages)
        self.assertIn("json", languages)

    def test_json_shape_codex_and_openai_endpoint_base(self):
        for target in ("codex", "openai"):
            data = self._payload([target])
            self.assertEqual(data["endpoint_base"],
                             "http://127.0.0.1:9200/v1", target)
            self.assertEqual(data["env"]["ATLASFABRIC_API_KEY"],
                             "<your-gateway-key>", target)

    def test_json_with_running_port_and_model(self):
        (self.root / "gateway.lock").write_text(
            json.dumps({"pid": os.getpid(), "port": 29317}), encoding="utf-8")
        config.write_engines(self.root, {
            "e1": {"type": "vllm", "models": ["local-m1"], "port": 1}}, 0)
        data = self._payload(["claude-code"])
        self.assertEqual(data["base_url"], "http://127.0.0.1:29317")
        self.assertEqual(data["model"], "local-m1")
        self.assertEqual(data["env"]["ANTHROPIC_MODEL"], "local-m1")

    def test_json_blocks_carry_placeholder_not_real_key(self):
        seed_upstreams(self.root, {
            "relay-a": {"base_url": "https://relay-a.example",
                        "api_key": "sk-live-upstream-credential",
                        "models": ["m"]}})
        cur = config.read_keys(self.root)
        config.write_keys(self.root, [
            {"id": "ops", "key": "sk-live-gateway-key", "enabled": True}],
            cur["revision"])
        for target in ("claude-code", "codex", "openai"):
            _, out = _run_cli([target, "--json"], self.root)
            self.assertNotIn("sk-live-upstream-credential", out, target)
            self.assertNotIn("sk-live-gateway-key", out, target)
            self.assertIn("<your-gateway-key>", out, target)


class ConnectReadOnlyPinTest(unittest.TestCase):
    """只读铁律回归钉：命令运行前后 HOME 快照不变（零写盘，纯 stdout）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name) / "home"
        self._env_patch = unittest.mock.patch.dict(os.environ, {
            "HOME": str(self.home),
            "ATLASFABRIC_HOME": "",  # 显式中立化，强制走 HOME 缺省解析
        })
        self._env_patch.start()

    def tearDown(self):
        self._env_patch.stop()
        self._tmp.cleanup()

    def _run_main(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(list(argv))
        return code, buf.getvalue()

    def test_home_snapshot_unchanged_default_root(self):
        # 缺省 root（HOME/.atlasfabric 不存在）：三目标 × 双形态全部走通且零落盘
        before = _snapshot(self.home)
        for target in ("claude-code", "codex", "openai"):
            for extra in ([], ["--json"]):
                code, out = self._run_main(["connect", target] + extra)
                self.assertEqual(code, 0, (target, extra))
                self.assertTrue(out.strip(), (target, extra))
        self.assertEqual(_snapshot(self.home), before)
        self.assertFalse((self.home / ".atlasfabric").exists())

    def test_home_snapshot_unchanged_with_seeded_root(self):
        # 配置齐备（含锁/密钥/配置域）也不得触发任何写路径
        self.home.mkdir(parents=True)
        root = self.home / ".atlasfabric"
        root.mkdir()
        config.load_root(root)
        (root / "gateway.lock").write_text(
            json.dumps({"pid": os.getpid(), "port": 29319}), encoding="utf-8")
        seed_upstreams(root, {
            "relay-a": {"base_url": "https://relay-a.example",
                        "api_key": "sk-live-x", "models": ["m"]}})
        before = _snapshot(self.home)
        for target in ("claude-code", "codex", "openai"):
            for extra in ([], ["--json"]):
                code, _ = self._run_main(["connect", target] + extra)
                self.assertEqual(code, 0, (target, extra))
        self.assertEqual(_snapshot(self.home), before)

    def test_connect_subcommand_dispatch_via_main(self):
        code, out = self._run_main(["connect", "openai"])
        self.assertEqual(code, 0)
        self.assertIn("ATLASFABRIC_BASE_URL", out)
        # --root 经 connect 子命令自身解析（config 组同则）
        with tempfile.TemporaryDirectory() as other:
            code, out = self._run_main(
                ["connect", "codex", "--root", other])
            self.assertEqual(code, 0)
            self.assertIn("http://127.0.0.1:9200/v1", out)


if __name__ == "__main__":
    unittest.main()
