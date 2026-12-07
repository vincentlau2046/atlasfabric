# 终审 I16（计划 §A3 用户第三批裁决补充）：`config` CLI 子命令组——
# export（跨端脱敏导出：profiles 明文可携 / bindings 只出形状 / secrets 指纹）
# + diff（一级：本机 vs 当前 schema/模板升级漂移；二级：--against 他端导出对比）。
import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from atlasfabric_gateway import __main__, config
from tests._harness import seed_upstreams


def _run_cli(argv, root):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = __main__._cmd_config(list(argv), root)
    return code, buf.getvalue()


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:16]


class ConfigExportTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)
        seed_upstreams(self.root, {
            "relay-a": {"base_url": "https://relay-a.example",
                        "api_key": "sk-export-raw-credential", "models": ["model-a"]},
        })
        cur = config.read_keys(self.root)
        config.write_keys(self.root, cur["keys"] + [
            {"id": "ops", "key": "sk-gw-raw-key", "enabled": True}],
            cur["revision"])

    def tearDown(self):
        self._tmp.cleanup()

    def test_export_redacts_bindings_shapes_and_secret_values(self):
        code, out = _run_cli(["export"], self.root)
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["atlasfabric_export"], 1)
        # profiles 明文可携（不含凭据值——credential_ref 只是引用名）
        self.assertEqual(data["profiles"]["relay-a"]["models"], ["model-a"])
        self.assertEqual(data["profiles"]["relay-a"]["credential_ref"],
                         "upstreams/relay-a")
        # bindings 只出形状：字段名在、端点值不出境
        self.assertIn("openai_base_url", data["bindings"]["relay-a"]["fields"])
        self.assertNotIn("https://", json.dumps(data["bindings"]))
        # secrets/keys 只出指纹：原始值与完整摘要都不在输出里
        self.assertEqual(data["secrets"]["upstreams/relay-a"],
                         _digest("sk-export-raw-credential"))
        self.assertNotIn("sk-export-raw-credential", out)
        keys = {k["id"]: k for k in data["keys"]}
        self.assertEqual(keys["ops"]["digest"], _digest("sk-gw-raw-key"))
        self.assertNotIn("sk-gw-raw-key", out)
        # 摘要是截断指纹（16 hex），不是完整 sha256
        self.assertNotIn(hashlib.sha256(b"sk-gw-raw-key").hexdigest(), out)

    def test_export_out_writes_file(self):
        dst = Path(self._tmp.name) / "export.json"
        code, out = _run_cli(["export", "--out", str(dst)], self.root)
        self.assertEqual(code, 0)
        data = json.loads(dst.read_text(encoding="utf-8"))
        self.assertEqual(data["profiles"]["relay-a"]["credential_ref"],
                         "upstreams/relay-a")


class ConfigDiffTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"

    def tearDown(self):
        self._tmp.cleanup()

    def _cli(self, *argv):
        return _run_cli(list(argv), self.root)

    def test_diff_fresh_scaffold_no_drift(self):
        self.assertEqual(__main__._cmd_init(self.root), 0)
        code, out = self._cli("diff")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["drift"], [])

    def test_diff_detects_schema_broken(self):
        self.assertEqual(__main__._cmd_init(self.root), 0)
        p = self.root / "config" / "profiles.json"
        data = json.loads(p.read_text(encoding="utf-8"))
        data["profiles"]["legacy"] = {
            "kind": "cloud", "models": ["m"], "credential_ref": None,
            "ingress": {"openai": True, "anthropic": True}, "enabled": True,
            "source": "user", "note": "", "legacy_field": 1}
        p.write_text(json.dumps(data), encoding="utf-8")
        code, out = self._cli("diff")
        self.assertEqual(code, 1)
        drift = json.loads(out)["drift"]
        self.assertTrue(any("profiles.json" in d and "legacy_field" in d
                            for d in drift), drift)

    def test_diff_against_export_reports_domain_changes(self):
        # 他端导出对比（二级）：新增/移除/变更按域逐条呈现
        self.assertEqual(__main__._cmd_init(self.root), 0)
        # 导出侧（对端机器）：既有 relay-a + extra 轮换前 key
        seed_upstreams(self.root, {
            "relay-a": {"base_url": "https://relay-a.example",
                        "api_key": "sk-old-key", "models": ["model-a"]},
            "gone": {"base_url": "https://gone.example",
                     "api_key": "sk-gone", "models": ["m-gone"]},
        })
        expfile = self.base / "other.json"
        code, _ = self._cli("export", "--out", str(expfile))
        self.assertEqual(code, 0)
        # 本机演进：移除 gone；relay-a 轮换 key + 加模型；新增 fresh
        cur = config.read_profiles(self.root)
        curb = config.read_bindings(self.root)
        profs = dict(cur["profiles"])
        bnds = dict(curb["bindings"])
        profs.pop("gone")
        bnds.pop("gone")
        profs["relay-a"]["models"] = ["model-a", "model-b"]
        profs["fresh"] = {"kind": "cloud", "models": ["m-f"],
                          "credential_ref": None,
                          "ingress": {"openai": True, "anthropic": True},
                          "enabled": True, "source": "user", "note": ""}
        bnds["fresh"] = {"openai_base_url": "https://fresh.example",
                         "host_scope": "this-host"}
        config.write_profiles(self.root, profs, cur["revision"])
        config.write_bindings(self.root, bnds, curb["revision"])
        config.write_secret(self.root, "upstreams/relay-a", "sk-new-key")
        code, out = self._cli("diff", "--against", str(expfile))
        self.assertEqual(code, 1)
        lines = "\n".join(json.loads(out)["differences"])
        self.assertIn("fresh", lines)          # 新增 profile
        self.assertIn("gone", lines)           # 移除 profile
        self.assertIn("relay-a", lines)        # 内容/凭据变更
        # 完全一致 → exit 0
        code, _ = self._cli("export", "--out", str(expfile))
        self.assertEqual(code, 0)
        code, out = self._cli("diff", "--against", str(expfile))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["differences"], [])


class ConfigExportFileSafetyTest(unittest.TestCase):
    """自动评审（终审修复批次后）#8：--out 跟随符号链接会写穿目标文件；
    O_CREAT|O_TRUNC 对已存在文件不收敛权限。O_NOFOLLOW 拒链接（fail-closed
    干净报错）；fchmod 恒定 0600。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_export_out_rejects_symlink_and_pins_0600(self):
        target = self.root / "target.txt"
        target.write_text("keep-me", encoding="utf-8")
        link = self.root / "out.json"
        link.symlink_to(target)
        code, out = _run_cli(["export", "--out", str(link)], self.root)
        self.assertEqual(code, 2)
        self.assertIn("out_unwritable", out)
        self.assertEqual(target.read_text(), "keep-me")  # 未写穿
        plain = self.root / "plain.json"
        plain.write_text("{}", encoding="utf-8")
        plain.chmod(0o644)
        code, out = _run_cli(["export", "--out", str(plain)], self.root)
        self.assertEqual(code, 0)
        self.assertEqual(plain.stat().st_mode & 0o777, 0o600)
