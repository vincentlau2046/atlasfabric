# 0.1.6 Task 3：IF → AF 显式导入首批（importer.py）。
# fixture 全合成凭据；security.db 只有 digest（不可迁移）——预览如实声明。
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from atlasfabric_gateway import config, importer


IF_YAML = """\
# IF 导出快照（合成数据）
providers:
  relay-a:
    openai_base: https://relay-a.example/v1
    api_key: sk-if-synthetic-0001
    enabled_models:
      - model-a
      - model-b
    routing_default: model-a
  relay-b:
    openai_base: https://relay-b.example/v1
    api_key: sk-if-synthetic-0002
    enabled_models: []
    models:
      model-c:
        model_id: model-c-full
        supports_vision: true
"""


def _make_if_root(base: Path, yaml_text: str = IF_YAML,
                  keys: int = 2, broken_yaml: bool = False,
                  broken_db: bool = False) -> Path:
    src = base / "ifroot"
    src.mkdir(parents=True, exist_ok=True)
    (src / "cloud_provider.yaml").write_text(
        "providers: [broken\n" if broken_yaml else yaml_text, encoding="utf-8")
    if keys:
        db = src / "security.db"
        if broken_db:
            db.write_bytes(b"this is not a sqlite database")
        else:
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE api_keys (id TEXT, digest TEXT, name TEXT,"
                        " models TEXT, created_at TEXT, expires_at TEXT,"
                        " revoked_at TEXT)")
            for i in range(keys):
                con.execute("INSERT INTO api_keys VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (f"key-{i}", f"digest-{i}", f"keyname-{i}", None,
                             "2026-01-01T00:00:00Z", None, None))
            con.commit()
            con.close()
    return src


class PreviewTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_yaml_subset_empty_flow_collections(self):
        # IF yaml.safe_dump 把空列表/空映射写成 flow 风格 [] / {} —— 必须接受；
        # 非空 flow 仍拒绝（fail-closed）
        doc = importer._parse_yaml_subset(
            "providers:\n  p:\n    enabled_models: []\n    models: {}\n")
        self.assertEqual(doc, {"providers": {"p": {"enabled_models": [], "models": {}}}})
        with self.assertRaises(importer._YamlError):
            importer._parse_yaml_subset("x: [a, b]")

    def test_preview_upstream_candidates_shape(self):
        src = _make_if_root(self.base)
        p = importer.preview(self.root, src)
        self.assertIn("source_fingerprint", p)
        self.assertEqual([u["name"] for u in p["upstreams"]], ["relay-a", "relay-b"])
        a = p["upstreams"][0]
        self.assertEqual(a["base_url"], "https://relay-a.example")  # /v1 剥离（AF 约定）
        self.assertEqual(a["models"], ["model-a", "model-b"])
        self.assertTrue(a["has_key"])
        # enabled_models 空回退 models 字典键
        self.assertEqual(p["upstreams"][1]["models"], ["model-c"])
        # 密钥值绝不进预览
        self.assertNotIn("sk-if-synthetic-0001", json.dumps(p))

    def test_preview_keys_digest_only_metadata(self):
        src = _make_if_root(self.base, keys=3)
        p = importer.preview(self.root, src)
        self.assertEqual(p["keys"]["count"], 3)
        self.assertFalse(p["keys"]["migratable"])
        self.assertTrue(p["keys"]["note"])

    def test_preview_conflicts_and_idempotent(self):
        src = _make_if_root(self.base)
        # AF 既有同名不同值 → conflict；同值 → 幂等候选（不进 conflicts）
        config.write_upstreams(self.root, {
            "relay-a": {"base_url": "https://other.example", "api_key": "x",
                        "models": ["m"]},
            "relay-b": {"base_url": "https://relay-b.example",
                        "api_key": "sk-if-synthetic-0002",
                        "models": ["model-c"]},
        }, 0)
        p = importer.preview(self.root, src)
        self.assertEqual([c["name"] for c in p["conflicts"]], ["relay-a"])
        # AF 独有 relay-b 之外还声明了别的 → 不受影响（不在预览里）

    def test_preview_engine_model_conflict_fail_closed(self):
        src = _make_if_root(self.base)
        config.write_engines(self.root, {
            "e1": {"type": "vllm", "models": ["model-a"], "port": 28001,
                   "gpu_role": "exclusive",
                   "launch": {"argv": ["x"]}, "ready_timeout": 10}}, 0)
        p = importer.preview(self.root, src)
        relay_a = next(c for c in p["conflicts"] if c["name"] == "relay-a")
        self.assertIn("engine", relay_a["reason"])

    def test_preview_unparseable_fail_closed(self):
        src = _make_if_root(self.base, broken_yaml=True, broken_db=True)
        p = importer.preview(self.root, src)
        files = [u["file"] for u in p["unparseable"]]
        self.assertIn("cloud_provider.yaml", files)
        self.assertIn("security.db", files)
        self.assertEqual(p["upstreams"], [])

    def test_preview_empty_source_dir(self):
        src = self.base / "empty"
        src.mkdir()
        p = importer.preview(self.root, src)
        self.assertEqual(p["upstreams"], [])
        self.assertEqual(p["keys"]["count"], 0)
        self.assertEqual(p["conflicts"], [])


class ApplyTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)
        self.src = _make_if_root(self.base)

    def tearDown(self):
        self._tmp.cleanup()

    def test_apply_requires_confirmation(self):
        with self.assertRaises(importer.ImportConfirmationRequired):
            importer.apply(self.root, self.src, confirmed=False)

    def test_apply_writes_upstreams_and_state(self):
        out = importer.apply(self.root, self.src, confirmed=True)
        self.assertEqual(out["status"], "applied")
        self.assertEqual(sorted(out["imported_upstreams"]), ["relay-a", "relay-b"])
        view = config.read_upstreams(self.root)
        self.assertEqual(view["upstreams"]["relay-a"]["base_url"],
                         "https://relay-a.example")
        self.assertEqual(view["upstreams"]["relay-a"]["api_key"],
                         "sk-if-synthetic-0001")
        self.assertEqual(view["upstreams"]["relay-b"]["models"], ["model-c"])
        state = json.loads(
            (self.root / "data" / "import_state.json").read_text())
        self.assertEqual(state["source_fingerprint"], out["fingerprint"])
        # keys 域绝不写入（digest 不可迁移）
        self.assertEqual(config.read_keys(self.root).get("keys", []) or [], [])

    def test_apply_same_fingerprint_noop(self):
        importer.apply(self.root, self.src, confirmed=True)
        out = importer.apply(self.root, self.src, confirmed=True)
        self.assertEqual(out["status"], "noop")
        view = config.read_upstreams(self.root)
        self.assertEqual(len(view["upstreams"]), 2)  # 无副本

    def test_apply_conflict_needs_overwrite_and_zero_write(self):
        config.write_upstreams(self.root, {
            "relay-a": {"base_url": "https://other.example", "api_key": "x",
                        "models": ["m"]}}, 0)
        with self.assertRaises(importer.ImportConflict) as ctx:
            importer.apply(self.root, self.src, confirmed=True)
        self.assertEqual([c["name"] for c in ctx.exception.conflicts], ["relay-a"])
        # 零写入
        view = config.read_upstreams(self.root)
        self.assertEqual(view["upstreams"]["relay-a"]["base_url"],
                         "https://other.example")
        out = importer.apply(self.root, self.src, confirmed=True, overwrite=True)
        self.assertEqual(out["status"], "applied")
        view = config.read_upstreams(self.root)
        self.assertEqual(view["upstreams"]["relay-a"]["base_url"],
                         "https://relay-a.example")

    def test_apply_engine_model_conflict_never_bypassed(self):
        config.write_engines(self.root, {
            "e1": {"type": "vllm", "models": ["model-a"], "port": 28002,
                   "gpu_role": "exclusive",
                   "launch": {"argv": ["x"]}, "ready_timeout": 10}}, 0)
        with self.assertRaises(importer.ImportConflict):
            importer.apply(self.root, self.src, confirmed=True, overwrite=True)
        view = config.read_upstreams(self.root)
        self.assertEqual(view["upstreams"], {})  # 零写入

    def test_apply_unparseable_source_refused(self):
        bad = _make_if_root(self.base / "b", broken_yaml=True)
        with self.assertRaises(importer.ImportSourceError):
            importer.apply(self.root, bad, confirmed=True)


if __name__ == "__main__":
    unittest.main()
