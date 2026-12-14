# 云端块（0.1.5 P1）Step 1：cloud.json CAS 域 + secrets 0600 + 预设加载 + 指纹。
# 语义锚：IF cloud_discovery.py（v7.12.47 基线）——floor/别名/指纹规则见计划 P1 节。
import os
import stat
import tempfile
import unittest
from pathlib import Path

from atlasfabric_gateway import cloud, config
from atlasfabric_gateway.config import ConfigError, RevisionConflict, load_root


class CloudConfigDomainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        load_root(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_read_missing_file_returns_empty_domain(self):
        data = cloud.read_cloud(self.root)
        self.assertEqual(data, {"revision": 0, "providers": {}, "retired_aliases": {}})

    def test_write_cas_roundtrip(self):
        rev = cloud.write_cloud(self.root, {"providers": {"p1": {"preset_id": "deepseek"}}, "retired_aliases": {}}, 0)
        self.assertEqual(rev, 1)
        data = cloud.read_cloud(self.root)
        self.assertEqual(data["providers"]["p1"]["preset_id"], "deepseek")
        self.assertEqual(data["revision"], 1)

    def test_write_conflict_raises_with_current_revision(self):
        cloud.write_cloud(self.root, {"providers": {}, "retired_aliases": {}}, 0)
        with self.assertRaises(RevisionConflict) as cm:
            cloud.write_cloud(self.root, {"providers": {}, "retired_aliases": {}}, 0)
        self.assertEqual(cm.exception.current_revision, 1)

    def test_corrupt_file_raises_config_error(self):
        path = cloud.cloud_path(self.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(ConfigError):
            cloud.read_cloud(self.root)

    def test_unknown_fields_preserved(self):
        body = {"providers": {"p1": {"preset_id": "x", "vendor_unknown_key": {"a": 1}}}, "retired_aliases": {}}
        cloud.write_cloud(self.root, body, 0)
        data = cloud.read_cloud(self.root)
        self.assertEqual(data["providers"]["p1"]["vendor_unknown_key"], {"a": 1})

    def test_load_root_validates_cloud_json(self):
        cloud.write_cloud(self.root, {"providers": {}, "retired_aliases": {}}, 0)
        cloud.cloud_path(self.root).write_text("broken", encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_root(self.root)

    def test_file_mode_0644(self):
        cloud.write_cloud(self.root, {"providers": {}, "retired_aliases": {}}, 0)
        self.assertEqual(stat.S_IMODE(cloud.cloud_path(self.root).stat().st_mode), 0o644)


class SecretsStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_set_then_read_secret(self):
        cloud.secrets_set(self.root, "ATLASFABRIC_DEEPSEEK_KEY", "sk-test-123")
        self.assertEqual(cloud.secrets_get(self.root, "ATLASFABRIC_DEEPSEEK_KEY"), "sk-test-123")

    def test_secrets_set_rejects_if_template_shape(self):
        # H1（0.1.31 D4/C3，Mac M1 提案强制修正=双写口）：IF 代模板串
        # （${...}）非密值——AF 不解析模板，模板串入 secrets 必假红。
        # cloud.secrets_set 为 provider 创建/替换的独立第二写口，与
        # config.write_secret 同则拒收（SecretTemplateError）。
        with self.assertRaises(config.SecretTemplateError):
            cloud.secrets_set(self.root, "ATLASFABRIC_A_KEY", "${DEEPSEEK_KEY}")
        with self.assertRaises(config.SecretTemplateError):
            cloud.secrets_set(self.root, "ATLASFABRIC_A_KEY", "sk-${x}-tail")
        # $ 非 ${ 形态=明文合法值，放行
        cloud.secrets_set(self.root, "ATLASFABRIC_A_KEY", "sk-$plain-dollar")
        self.assertEqual(cloud.secrets_get(self.root, "ATLASFABRIC_A_KEY"),
                         "sk-$plain-dollar")

    def test_missing_secret_returns_none(self):
        self.assertIsNone(cloud.secrets_get(self.root, "ATLASFABRIC_NOPE_KEY"))

    def test_file_mode_0600_and_env_format(self):
        cloud.secrets_set(self.root, "ATLASFABRIC_A_KEY", "v1")
        path = cloud.secrets_path(self.root)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        text = path.read_text(encoding="utf-8")
        self.assertIn("ATLASFABRIC_A_KEY=v1", text)

    def test_rewrite_preserves_other_secrets(self):
        cloud.secrets_set(self.root, "ATLASFABRIC_A_KEY", "v1")
        cloud.secrets_set(self.root, "ATLASFABRIC_B_KEY", "v2")
        cloud.secrets_set(self.root, "ATLASFABRIC_A_KEY", "v1-new")
        self.assertEqual(cloud.secrets_get(self.root, "ATLASFABRIC_B_KEY"), "v2")
        self.assertEqual(cloud.secrets_get(self.root, "ATLASFABRIC_A_KEY"), "v1-new")

    def test_delete_secret(self):
        cloud.secrets_set(self.root, "ATLASFABRIC_A_KEY", "v1")
        cloud.secrets_delete(self.root, "ATLASFABRIC_A_KEY")
        self.assertIsNone(cloud.secrets_get(self.root, "ATLASFABRIC_A_KEY"))
        cloud.secrets_delete(self.root, "ATLASFABRIC_A_KEY")  # 幂等

    def test_secrets_dir_mode_0700(self):
        cloud.secrets_set(self.root, "K", "v")
        self.assertEqual(stat.S_IMODE((self.root / "secrets").stat().st_mode) & 0o777, 0o700)

    def test_all_secrets_read(self):
        cloud.secrets_set(self.root, "K1", "v1")
        cloud.secrets_set(self.root, "K2", "v2")
        self.assertEqual(cloud.secrets_all(self.root), {"K1": "v1", "K2": "v2"})


class PresetsStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_bundled_presets_load(self):
        presets = cloud.load_presets(self.root)
        self.assertIn("deepseek", presets)
        self.assertEqual(len(presets), 9)
        self.assertEqual(presets["deepseek"]["env_var"], "ATLASFABRIC_DEEPSEEK_KEY")

    def test_user_override_wins_whole_set(self):
        override = self.root / "config" / "cloud_presets.json"
        override.parent.mkdir(parents=True, exist_ok=True)
        override.write_text('{"presets": {"mine": {"display_name": "X", "env_var": "", "discovery": false}}}',
                            encoding="utf-8")
        presets = cloud.load_presets(self.root)
        self.assertEqual(list(presets), ["mine"])

    def test_corrupt_user_override_fails_closed(self):
        override = self.root / "config" / "cloud_presets.json"
        override.parent.mkdir(parents=True, exist_ok=True)
        override.write_text("{broken", encoding="utf-8")
        with self.assertRaises(ConfigError):
            cloud.load_presets(self.root)


class FingerprintTest(unittest.TestCase):
    def test_fingerprint_stable_and_content_sensitive(self):
        rec = {"name": "p1", "enabled": True}
        fp1 = cloud.provider_fingerprint(rec)
        self.assertEqual(fp1, cloud.provider_fingerprint(dict(rec)))
        self.assertEqual(len(fp1), 16)
        changed = dict(rec, enabled=False)
        self.assertNotEqual(fp1, cloud.provider_fingerprint(changed))

    def test_fingerprint_key_order_insensitive(self):
        a = cloud.provider_fingerprint({"name": "p", "a": 1, "b": 2})
        b = cloud.provider_fingerprint({"b": 2, "a": 1, "name": "p"})
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()


class FloorTest(unittest.TestCase):
    def test_floor_union_enabled_models_and_specs(self):
        rec = {"enabled_models": ["m/a", "m/b"], "model_specs": {"m/b": {}, "m/c": {}}}
        self.assertEqual(cloud.floor_models(rec), ["m/a", "m/b", "m/c"])

    def test_floor_empty_record(self):
        self.assertEqual(cloud.floor_models({}), [])


class AliasValidationTest(unittest.TestCase):
    def _ok(self, alias, **kw):
        return cloud.validate_alias(
            alias,
            local_names=kw.get("local_names", set()),
            pool_names=kw.get("pool_names", set()),
            provider_floor=kw.get("provider_floor", set()),
            other_aliases=kw.get("other_aliases", set()),
            retired_aliases=kw.get("retired_aliases", set()),
        )

    def test_accepts_legal_alias(self):
        for a in ("deep-v4", "my.alias_1:x@y-z", "A9"):
            self.assertEqual(self._ok(a), "")

    def test_rejects_empty_space_slash_illegal(self):
        for a in ("", "has space", "has/slash", "a$b", "别名"):
            self.assertNotEqual(self._ok(a), "")

    def test_rejects_reserved_prefix_and_collisions(self):
        self.assertNotEqual(self._ok("fabric-x"), "")
        self.assertNotEqual(self._ok("dup", other_aliases={"dup"}), "")
        self.assertNotEqual(self._ok("m1", provider_floor={"m1"}), "")
        self.assertNotEqual(self._ok("m1", local_names={"m1"}), "")
        self.assertNotEqual(self._ok("m1", pool_names={"m1"}), "")
        self.assertNotEqual(self._ok("m1", retired_aliases={"m1"}), "")


class ResolveCloudModelTest(unittest.TestCase):
    def setUp(self):
        self.providers = {
            "deepseek": {
                "enabled": True,
                "enabled_models": ["deepseek-v4"],
                "model_specs": {"ds-flash": {"model_id": "deepseek/deepseek-v4-flash"}},
                "aliases": {"ds4": "deepseek-v4"},
            },
            "anthropic": {
                "enabled": False,
                "enabled_models": ["claude-x"],
            },
        }

    def test_alias_resolution(self):
        self.assertEqual(cloud.resolve_cloud_model(self.providers, "ds4"), ("deepseek", "deepseek-v4"))

    def test_exact_floor_first_wins(self):
        self.assertEqual(cloud.resolve_cloud_model(self.providers, "deepseek-v4"), ("deepseek", "deepseek-v4"))

    def test_spec_short_name(self):
        self.assertEqual(cloud.resolve_cloud_model(self.providers, "ds-flash"), ("deepseek", "deepseek/deepseek-v4-flash"))

    def test_disabled_provider_not_resolved(self):
        self.assertIsNone(cloud.resolve_cloud_model(self.providers, "claude-x"))

    def test_no_match_returns_none(self):
        self.assertIsNone(cloud.resolve_cloud_model(self.providers, "unknown"))


class ProbeAnthropicBaseConventionTest(unittest.TestCase):
    """A-B11 闭合面扩展（R-T9-3）：云探针 anthropic base 双约定——尾 /v1→+/messages、
    裸 base→+/v1/messages（IF forwarder.py:375-379 同构；组2 2a278c3 修直路/池路径，
    cloud.py:353 探针同病由本例钉）。"""

    def _probe_path(self, base: str) -> str:
        import json as _json
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        captured = {}

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                captured["path"] = self.path
                body = _json.dumps({"content": [{"type": "text", "text": "x"}],
                                    "usage": {"input_tokens": 1, "output_tokens": 1}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        srv = HTTPServer(("127.0.0.1", 0), H)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            out = cloud.probe(base.format(port=port), api_key="sk-probe-x",
                              protocol="anthropic", probe_model="p-model")
            self.assertTrue(out.get("pass"), out)
        finally:
            srv.shutdown()
        return captured["path"]

    def test_bare_base_gets_v1_messages(self):
        self.assertEqual(self._probe_path("http://127.0.0.1:{port}"),
                         "/v1/messages")

    def test_v1_tail_gets_messages_without_double_prefix(self):
        # 尾 /v1 → base+/messages = /v1/messages；若双前缀会成 /v1/v1/messages
        self.assertEqual(self._probe_path("http://127.0.0.1:{port}/v1"),
                         "/v1/messages")
