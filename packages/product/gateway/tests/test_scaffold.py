# A3（Task 8）：零起点配置脚手架 + 零实例配置防回归断言。
# 规则源：计划 §A3（配置与代码隔离裁决）——仓与制品零实例配置；模板与 CLI
# 文档是配置的交付形态；模板/示例不得出现真实端点或凭据形值。
import json
import subprocess
import sys
import unittest
from pathlib import Path

from atlasfabric_gateway import config, locking

PKG = Path(__file__).resolve().parent.parent
TEMPLATES = PKG / "atlasfabric_gateway" / "config_templates"
REPO = PKG.parent.parent.parent  # worktree 根


def _load(name: str):
    return json.loads((TEMPLATES / name).read_text(encoding="utf-8"))


class TemplateShapeTest(unittest.TestCase):
    """模板 = 字段参考的最小载体：合法 JSON、过校验、占位端点、零凭据形值。"""

    def test_templates_parse_and_pass_validation(self):
        profiles = _load("profiles.json")
        bindings = _load("bindings.json")
        keys = _load("keys.json")
        health = _load("health.json")
        self.assertIsInstance(profiles.get("profiles"), dict)
        self.assertIsInstance(bindings.get("bindings"), dict)
        self.assertIsInstance(keys.get("keys"), list)
        self.assertEqual(health, {"interval_s": 60})
        # 模板条目过网关同一校验（schema 参考不漂移）
        from atlasfabric_gateway import server as server_mod
        self.assertEqual(server_mod._validate_profiles(profiles["profiles"]), [])
        self.assertEqual(server_mod._validate_bindings(bindings["bindings"]), [])
        self.assertEqual(server_mod._validate_keys(keys["keys"]), [])

    def test_template_entries_disabled_and_placeholder(self):
        profiles = _load("profiles.json")
        bindings = _load("bindings.json")
        # 零起点安全：示例条目一律 enabled=false（拷贝即用不会劫持路由）
        for pid, spec in profiles["profiles"].items():
            self.assertIs(spec["enabled"], False, f"{pid}: 模板条目必须 disabled")
        for bid, bnd in bindings["bindings"].items():
            host = bnd["openai_base_url"].split("//", 1)[-1].split("/", 1)[0]
            self.assertTrue(
                host.endswith(".example") or host.startswith("127.0.0.1"),
                f"{bid}: 模板端点必须是占位域（.example/回环），得 {host}")

    def test_templates_free_of_credential_shapes(self):
        # 防回归扫描（Review Focus）：模板/示例不得出现真实端点或凭据形值。
        # 占位符形态仅允许：your-provider.example / 127.0.0.1 / REPLACE_ME 类
        # 全大写占位；sk- 前缀真实长度密钥形一律拒绝。
        import re
        for p in sorted(TEMPLATES.glob("*")):
            text = p.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"sk-[A-Za-z0-9_-]{8,}", text),
                              f"{p.name}: 出现真实形密钥")
            for m in re.finditer(r"https?://([^/\s\"']+)", text):
                host = m.group(1).split(":")[0]
                self.assertTrue(host.endswith(".example") or host == "127.0.0.1",
                                f"{p.name}: 非占位端点 {m.group(1)}")


class ZeroInstanceConfigTest(unittest.TestCase):
    """配置不是代码：仓与制品零实例配置（不得走 git/PR 流）。"""

    def test_repo_carries_no_instance_config(self):
        offenders = []
        skip_parts = {"node_modules", "__pycache__", "config_templates"}
        for marker in ("profiles.json", "bindings.json", "keys.json"):
            for p in REPO.rglob(marker):
                parts = p.relative_to(REPO).parts
                # 点目录（.git/.superpowers/.pytest_cache…）与三方依赖树不参与
                if any(part.startswith(".") or part in skip_parts for part in parts[:-1]):
                    continue
                offenders.append("/".join(parts))
        self.assertEqual(offenders, [])


class InitCliTest(unittest.TestCase):
    """`python -m atlasfabric_gateway init`：零起点路径——生成实例脚手架，
    已有配置拒绝覆盖（fail-closed）。"""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix="af-init-")
        self.root = Path(self.tmp) / "afroot"

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, *argv, env=None):
        return subprocess.run(
            [sys.executable, "-m", "atlasfabric_gateway", *argv],
            capture_output=True, text=True, timeout=60, env=env)

    def test_init_scaffolds_fresh_root(self):
        r = self._run("init", "--root", str(self.root))
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out["created"], ["profiles.json", "bindings.json", "keys.json", "health.json"])
        # 实例文件 0600
        for name in ("profiles.json", "keys.json"):
            mode = (self.root / "config" / name).stat().st_mode & 0o777
            self.assertEqual(mode, 0o600, name)
        # secrets 目录就位（0700），init 零明文（迁移归首启，init 不写 secrets）
        sdir = self.root / "secrets"
        self.assertTrue(sdir.is_dir())
        self.assertEqual(sdir.stat().st_mode & 0o777, 0o700)
        self.assertEqual(list(sdir.rglob("*")), [])
        # 实例配置可被网关读路径消费（schema 一致性：load_root 校验通过）
        config.load_root(self.root)
        view = config.read_profiles(self.root)
        self.assertEqual(view["revision"], 0)
        for spec in view["profiles"].values():
            self.assertIs(spec["enabled"], False)
        # 首启迁移收敛示例 key（payload 形 → ref 形零明文），disabled 语义保留
        entry = config.read_keys(self.root)["keys"][0]
        self.assertEqual(entry["ref"], "keys/example")
        self.assertNotIn("key", entry)
        self.assertIs(entry["enabled"], False)

    def test_ensure_layout_owner_only_under_lax_umask(self):
        # 自动评审（MacF1 修复批次）#1：首启骨架目录权限不随 umask 松动——
        # 请求日志/配置属隐私面，默认仅属主可入（secrets 既有 0700 同规）。
        # 存量目录不回溯收紧（mkdir exist_ok 不 chmod，与 0.1.8 语义一致）。
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "lax-root"
            old = os.umask(0o002)
            try:
                config._ensure_layout(d)
            finally:
                os.umask(old)
            self.assertEqual(d.stat().st_mode & 0o777, 0o700)
            for sub in ("config", "data", "logs", "secrets"):
                self.assertEqual((d / sub).stat().st_mode & 0o777, 0o700)
        return

    def test_init_refuses_existing_config(self):
        self.root.mkdir(parents=True)
        (self.root / "config").mkdir()
        (self.root / "config" / "profiles.json").write_text(
            '{"revision": 1, "profiles": {}}', encoding="utf-8")
        r = self._run("init", "--root", str(self.root))
        self.assertEqual(r.returncode, 5)
        out = json.loads(r.stdout)
        self.assertEqual(out["error"], "config_exists")
        # 原配置未被触碰
        self.assertEqual(json.loads(
            (self.root / "config" / "profiles.json").read_text(encoding="utf-8"))["revision"], 1)

    def test_init_refuses_legacy_store(self):
        # 安全评审 #9（Task 8）：0.1.7 旧 upstreams.json 存在 → init 拒绝。
        # 根因：migrate_legacy_upstreams 见 profiles+bindings 已齐即 no-op
        # （视为回滚材料）——脚手架先于迁移就位会让首启迁移静默跳过，
        # 操作员的旧上游被无声丢弃。
        (self.root / "config").mkdir(parents=True)
        (self.root / "config" / "upstreams.json").write_text(
            json.dumps({"upstreams": {"legacy-up": {
                "base_url": "https://legacy-host.example/v1",
                "models": ["legacy-model"], "api_key": ""}}}),
            encoding="utf-8")
        r = self._run("init", "--root", str(self.root))
        self.assertEqual(r.returncode, 5)
        out = json.loads(r.stdout)
        self.assertEqual(out["error"], "legacy_store_present")
        self.assertFalse((self.root / "config" / "profiles.json").exists())

    def test_init_refuses_when_gateway_lock_held(self):
        # 与网关启动同锁（gateway.lock）：并发启动窗口内 init 不得与迁移交错。
        self.root.mkdir(parents=True)
        lock = locking.acquire(self.root, 0)
        try:
            r = self._run("init", "--root", str(self.root))
            self.assertEqual(r.returncode, 4)
        finally:
            locking.release(lock)

    def test_init_default_root_from_env(self):
        # 缺省 root 语义 = config.resolve_root（--root > ATLASFABRIC_HOME > ~/.atlasfabric），
        # init 不另造：环境变量指向即落在该处，无需 --root。
        import os
        r = self._run("init", env={**os.environ, "ATLASFABRIC_HOME": str(self.root)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.root / "config" / "profiles.json").is_file())


if __name__ == "__main__":
    unittest.main()
