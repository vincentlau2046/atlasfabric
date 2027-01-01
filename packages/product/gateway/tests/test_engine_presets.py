"""AtlasInfer 分模型全长上下文典配、规划器、受管导入、场景一键切换与 CLI 全量测试（0.1.79）。

单测夹具遵循 fixture 脱敏红线：逻辑负例使用合成 example-model-a / example-model-b 目录；
另独立校验包内 atlasinfer_presets.json 全 8 档结构与 RTX 5090 D 32 GB / 61 GiB RAM 规划零阻塞。
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import tempfile
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest import mock

from atlasfabric_gateway import config, engine_presets
from tests._harness import GatewayFixture


def _http_json(url: str, method: str = "GET", body: dict | None = None
               ) -> tuple[int, dict, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8")), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8")), dict(exc.headers)


def _synthetic_catalog() -> dict:
    """严格脱敏合成典配目录（含两模型各自独立场景与互斥能力矩阵）。"""
    return {
        "schema_version": 1,
        "catalog_id": "synthetic-presets-test",
        "engine_version": "0.2.27",
        "default_image": "af-synthetic/atlasinfer:0.2.27",
        "min_builtin_context_tokens": 262144,
        "ram_sizing_policy": {
            "ram_os_desktop_mib": 12288,
            "ram_runtime_headroom_mib": 4096,
            "safety_factor": 0.85,
            "step_mib": 1024,
            "min_host_cache_mib": 2048,
        },
        "allowed_tuning_keys": [
            "profile", "max-concurrency", "max-context", "prefill-chunk",
            "kv-dtype", "kv-page-budget", "kv-resident", "qsa-indexer-dtype",
            "host-cache-mib", "disk-kv-path", "disk-kv-gib", "disk-kv-restore",
            "disk-kv-async", "spec", "qwen4-fixed-rows", "nvfp4-w4a16",
        ],
        "forbidden_keys": [
            "admin-token", "api-key", "host", "port", "admin-host", "admin-port",
            "model", "models-dir", "models-preset", "tls-cert", "tls-key",
        ],
        "models": {
            "example-model-a": {
                "display_name": "Synthetic Model A",
                "external_ple_required": False,
                "capabilities": {
                    "supports_kv_page_budget": True,
                    "supports_kv_resident_streaming": False,
                    "supports_qsa_indexer_dtype": False,
                    "supports_dflash2": True,
                    "dflash2_max_concurrency": 8,
                    "supports_qwen4_fixed_rows": False,
                    "supports_nvfp4_w4a16": True,
                    "certified_kv_dtypes": ["nvfp4", "int8"],
                },
                "scenarios": {
                    "model_a_512k_c6": {
                        "display_name": "Model A 512K C6",
                        "vram_kv_multiplier": 2.5,
                        "recommended_disk_kv_gib": 64,
                    },
                    "model_a_1m_c2": {
                        "display_name": "Model A 1M C2",
                        "vram_kv_multiplier": 2.2,
                        "recommended_disk_kv_gib": 64,
                    },
                },
                "default_preset_id": "example-model-a/workstation-512k-c6",
            },
            "example-model-b": {
                "display_name": "Synthetic Model B",
                "external_ple_required": True,
                "external_ple_filename": "example-b-ple.bin",
                "capabilities": {
                    "supports_kv_page_budget": False,
                    "supports_kv_resident_streaming": True,
                    "supports_qsa_indexer_dtype": True,
                    "supports_dflash2": False,
                    "supports_qwen4_fixed_rows": True,
                    "supports_nvfp4_w4a16": False,
                    "certified_kv_dtypes": ["rk8v4", "int8"],
                },
                "scenarios": {
                    "model_b_512k_c6": {
                        "display_name": "Model B 512K C6",
                        "vram_kv_multiplier": 1.2,
                        "recommended_disk_kv_gib": 64,
                    },
                },
                "default_preset_id": "example-model-b/workstation-512k-c6",
            },
        },
        "presets": [
            {
                "preset_id": "example-model-a/workstation-512k-c6",
                "model_id": "example-model-a",
                "name": "workstation-512k-c6",
                "display_name": "Model A 512K C6",
                "scenario": "model_a_512k_c6",
                "recommended": True,
                "tuning": {
                    "profile": "balanced",
                    "max-concurrency": 6,
                    "max-context": 524288,
                    "kv-dtype": "nvfp4",
                    "kv-page-budget": 6656,
                    "host-cache-mib": 16384,
                    "disk-kv-path": "/cache/spill",
                    "disk-kv-gib": 64,
                    "disk-kv-restore": True,
                    "disk-kv-async": True,
                },
                "resources": {
                    "min_vram_gib": 32,
                    "estimated_vram_mib": 29900,
                    "vram_free_mib": 2200,
                    "vram_kv_mib": 6656,
                    "ram_streamed_kv_mib": 0,
                    "recommended_host_ram_gib": 64,
                    "recommended_host_cache_mib": 16384,
                    "max_host_cache_mib": 32768,
                    "recommended_disk_kv_gib": 64,
                },
                "atlasfabric": {
                    "managed_adapter": "atlasinfer",
                    "gpu_role": "exclusive",
                    "openai_native": True,
                    "anthropic_native": True,
                    "verify_served_model": True,
                    "pull_policy": "never",
                    "health_url": "/readyz",
                    "container_port": 8080,
                    "admin_container_port": 8081,
                    "tuning_mount_target": "/run/atlasinfer/tuning.conf",
                    "cache_mount_target": "/cache",
                },
            },
            {
                "preset_id": "example-model-a/monorepo-1m-c2",
                "model_id": "example-model-a",
                "name": "monorepo-1m-c2",
                "display_name": "Model A 1M C2",
                "scenario": "model_a_1m_c2",
                "recommended": False,
                "tuning": {
                    "profile": "balanced",
                    "max-concurrency": 2,
                    "max-context": 1048576,
                    "prefill-chunk": 512,
                    "kv-dtype": "nvfp4",
                    "kv-page-budget": 7680,
                    "host-cache-mib": 16384,
                    "disk-kv-path": "/cache/spill",
                    "disk-kv-gib": 64,
                    "disk-kv-restore": True,
                    "disk-kv-async": True,
                },
                "resources": {
                    "min_vram_gib": 32,
                    "estimated_vram_mib": 29150,
                    "vram_free_mib": 3000,
                    "vram_kv_mib": 7680,
                    "ram_streamed_kv_mib": 0,
                    "recommended_host_ram_gib": 64,
                    "recommended_host_cache_mib": 16384,
                    "max_host_cache_mib": 32768,
                    "recommended_disk_kv_gib": 64,
                },
                "atlasfabric": {
                    "managed_adapter": "atlasinfer",
                    "gpu_role": "exclusive",
                    "openai_native": True,
                    "anthropic_native": True,
                    "verify_served_model": True,
                    "pull_policy": "never",
                    "health_url": "/readyz",
                    "container_port": 8080,
                    "admin_container_port": 8081,
                    "tuning_mount_target": "/run/atlasinfer/tuning.conf",
                    "cache_mount_target": "/cache",
                },
            },
            {
                "preset_id": "example-model-b/workstation-512k-c6",
                "model_id": "example-model-b",
                "name": "workstation-512k-c6",
                "display_name": "Model B 512K C6",
                "scenario": "model_b_512k_c6",
                "recommended": True,
                "tuning": {
                    "profile": "balanced",
                    "max-concurrency": 6,
                    "max-context": 524288,
                    "kv-dtype": "rk8v4",
                    "kv-resident": "auto",
                    "qsa-indexer-dtype": "int8",
                    "host-cache-mib": 8192,
                    "disk-kv-path": "/cache/spill",
                    "disk-kv-gib": 64,
                    "disk-kv-restore": True,
                    "disk-kv-async": True,
                },
                "resources": {
                    "min_vram_gib": 32,
                    "estimated_vram_mib": 30900,
                    "vram_free_mib": 1600,
                    "vram_kv_mib": 7400,
                    "ram_streamed_kv_mib": 25088,
                    "recommended_host_ram_gib": 64,
                    "recommended_host_cache_mib": 8192,
                    "max_host_cache_mib": 8192,
                    "recommended_disk_kv_gib": 64,
                },
                "atlasfabric": {
                    "managed_adapter": "atlasinfer",
                    "gpu_role": "exclusive",
                    "openai_native": True,
                    "anthropic_native": True,
                    "verify_served_model": True,
                    "pull_policy": "never",
                    "health_url": "/readyz",
                    "container_port": 8080,
                    "admin_container_port": 8081,
                    "tuning_mount_target": "/run/atlasinfer/tuning.conf",
                    "cache_mount_target": "/cache",
                },
            },
        ],
    }


class EnginePresetsCatalogAndValidationTest(unittest.TestCase):
    def test_builtin_catalog_valid_and_all_8_presets_plan_cleanly_on_32gb_61gib(self):
        cat = engine_presets.load_catalog()
        self.assertEqual(cat["schema_version"], 1)
        self.assertEqual(len(cat["presets"]), 8)
        self.assertEqual(engine_presets.validate_catalog(cat), [])
        # 实机 RTX 5090 D 32607 MiB + 61 GiB RAM 规划全部 ok、零阻塞
        hw = {"host_ram_mib": 62464, "gpu_vram_mib": 32607, "gpu_name": "RTX 5090 D", "gpu_present": True}
        for p in cat["presets"]:
            plan = engine_presets.plan_preset(p["preset_id"], catalog=cat, host_hw=hw)
            self.assertTrue(plan["ok"], f"{p['preset_id']} blocked: {plan['blocking_errors']}")
            self.assertGreaterEqual(plan["tuning"]["max-context"], 262144)
            self.assertGreaterEqual(plan["resources"]["ram_hot_kv_mib"], 2048)

    def test_validation_rejects_short_context_forbidden_unknown_cross_scenario_and_capabilities(self):
        cat = _synthetic_catalog()
        ma = cat["models"]["example-model-a"]
        mb = cat["models"]["example-model-b"]

        # 1) 禁止键
        iss = engine_presets.validate_tuning_dict({"admin-token": "x", "max-context": 262144}, ma, cat)
        self.assertTrue(any(i["code"] == "forbidden_tuning_key" for i in iss))
        # 2) 未知键
        iss = engine_presets.validate_tuning_dict({"unknown-flag": 1, "max-context": 262144}, ma, cat)
        self.assertTrue(any(i["code"] == "unknown_tuning_key" for i in iss))
        # 3) 越界短上下文
        iss = engine_presets.validate_tuning_dict({"max-context": 65536}, ma, cat)
        self.assertTrue(any(i["code"] == "invalid_preset_schema" for i in iss))
        # 4) prefill-chunk 非 128 倍数
        iss = engine_presets.validate_tuning_dict({"max-context": 262144, "prefill-chunk": 100}, ma, cat)
        self.assertTrue(any(i["code"] == "invalid_preset_schema" for i in iss))
        # 5) 能力互斥：Model B 不支持 kv-page-budget；Model A 不支持 kv-resident
        iss_b = engine_presets.validate_tuning_dict({"max-context": 262144, "kv-page-budget": 4096}, mb, cat)
        self.assertTrue(any(i["code"] == "unsupported_model_capability" for i in iss_b))
        iss_a = engine_presets.validate_tuning_dict({"max-context": 262144, "kv-resident": "auto"}, ma, cat)
        self.assertTrue(any(i["code"] == "unsupported_model_capability" for i in iss_a))
        # 6) DFlash2 并发 > 8 必须显式 spec=none
        iss_df = engine_presets.validate_tuning_dict({"max-context": 262144, "max-concurrency": 16}, ma, cat)
        self.assertTrue(any(i["code"] == "unsupported_model_capability" for i in iss_df))
        iss_df_ok = engine_presets.validate_tuning_dict(
            {"max-context": 262144, "max-concurrency": 16, "spec": "none"}, ma, cat
        )
        self.assertEqual(iss_df_ok, [])
        # 7) 未认证 kv-dtype
        iss_kv = engine_presets.validate_tuning_dict({"max-context": 262144, "kv-dtype": "fp8"}, ma, cat)
        self.assertTrue(any(i["code"] == "uncertified_kv_dtype" for i in iss_kv))
        # 8) 跨模型借用场景键
        bad_cat = _synthetic_catalog()
        bad_cat["presets"][0]["scenario"] = "model_b_512k_c6"
        iss_sc = engine_presets.validate_catalog(bad_cat)
        self.assertTrue(any(i["code"] == "unknown_model_scenario" for i in iss_sc))

    def test_planner_enforces_zero_swap_ram_and_vram_limits(self):
        cat = _synthetic_catalog()
        # 32 GiB RAM 导入高流式 KV 模型 B → fail-closed insufficient_host_ram
        plan_low_ram = engine_presets.plan_preset(
            "example-model-b/workstation-512k-c6",
            catalog=cat,
            host_ram_gib=32,
            gpu_vram_gib=32,
        )
        self.assertFalse(plan_low_ram["ok"])
        self.assertTrue(any(e["code"] == "insufficient_host_ram" for e in plan_low_ram["blocking_errors"]))

        # 24 GiB GPU 显存 → insufficient_gpu_vram
        plan_low_vram = engine_presets.plan_preset(
            "example-model-a/workstation-512k-c6",
            catalog=cat,
            host_ram_gib=64,
            gpu_vram_gib=24,
        )
        self.assertFalse(plan_low_vram["ok"])
        self.assertTrue(any(e["code"] == "insufficient_gpu_vram" for e in plan_low_vram["blocking_errors"]))

    def test_atomic_tuning_conf_rejects_symlink_and_enforces_0600(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            real_target = d / "real.conf"
            real_target.write_text("old = 1\n", encoding="utf-8")
            link = d / "link.conf"
            link.symlink_to(real_target)
            with self.assertRaises(engine_presets.PresetError) as ctx:
                engine_presets.write_tuning_conf_atomic(link, "profile = balanced\n")
            self.assertEqual(ctx.exception.code, "symlink_target_rejected")

            good = d / "sub" / "engine.conf"
            engine_presets.write_tuning_conf_atomic(good, "profile = balanced\n")
            st = os.lstat(good)
            self.assertEqual(stat.S_IMODE(st.st_mode), 0o600)
            self.assertEqual(good.read_text(encoding="utf-8"), "profile = balanced\n")


class EnginePresetsImportSwitchAndHttpTest(unittest.TestCase):
    def test_import_dry_run_apply_nesting_k11_and_delete_cleanup(self):
        cat = _synthetic_catalog()
        hw = {"host_ram_mib": 65536, "gpu_vram_mib": 32607, "gpu_name": "SynthGPU", "gpu_present": True}
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            model_dir = Path(td) / "models"
            cache_dir = Path(td) / "cache" / "m-a"
            model_dir.mkdir(parents=True)
            model_file = model_dir / "model-a.ninfer"
            model_file.write_bytes(b"synthetic-model-bytes")
            sha = hashlib.sha256(b"synthetic-model-bytes").hexdigest()

            base_payload = {
                "expected_revision": 0,
                "preset_id": "example-model-a/workstation-512k-c6",
                "engine_id": "eng-a",
                "model_path": str(model_file),
                "model_sha256": sha,
                "cache_dir": str(cache_dir),
                "device": "GPU-00000000-0000-0000-0000-000000000000",
                "port": 18090,
                "admin_port": 18091,
            }

            # 1) /cache 与模型目录嵌套 → 422 cache_dir_nested_with_model
            nested = dict(base_payload, cache_dir=str(model_dir / "nested-cache"))
            with self.assertRaises(engine_presets.PresetError) as ctx:
                engine_presets.import_preset(root, nested, catalog=cat, host_hw=hw)
            self.assertEqual(ctx.exception.code, "cache_dir_nested_with_model")

            # 2) dry_run=True 零写盘
            code, preview = engine_presets.import_preset(
                root, dict(base_payload, dry_run=True), catalog=cat, host_hw=hw
            )
            self.assertEqual(code, 200)
            self.assertTrue(preview["dry_run"])
            self.assertFalse(Path(preview["tuning_path"]).exists())
            self.assertEqual(config.read_engines(root)["engines"], {})

            # 3) K11 别名冲突（与现有池同名）→ 409 alias_conflict 零写入
            config._ensure_layout(root)
            config.write_pools(root, {
                "example-model-a": {
                    "enabled": True, "strategy": "priority_failover",
                    "max_attempts": 1, "candidates": [],
                }
            }, 0)
            with self.assertRaises(engine_presets.PresetError) as ctx2:
                engine_presets.import_preset(root, base_payload, catalog=cat, host_hw=hw)
            self.assertEqual(ctx2.exception.code, "alias_conflict")
            self.assertEqual(ctx2.exception.http, 409)
            config.write_pools(root, {}, 1)

            # 4) CAS 过期 expected_revision → 409 零写盘
            with self.assertRaises(engine_presets.PresetError) as ctx3:
                engine_presets.import_preset(
                    root, dict(base_payload, expected_revision=99), catalog=cat, host_hw=hw
                )
            self.assertEqual(ctx3.exception.code, "revision_conflict")
            self.assertFalse(engine_presets.managed_tuning_conf_path(root, "eng-a").exists())

            # 5) 正式 apply：原子落盘 0600 tuning.conf + 0700 cache_dir + CAS engines.json
            code, applied = engine_presets.import_preset(root, base_payload, catalog=cat, host_hw=hw)
            self.assertEqual(code, 200)
            self.assertTrue(applied["applied"])
            self.assertEqual(applied["revision"], 1)
            tpath = Path(applied["tuning_path"])
            self.assertTrue(tpath.is_file())
            self.assertEqual(stat.S_IMODE(os.lstat(tpath).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.lstat(cache_dir).st_mode), 0o700)
            saved = config.read_engines(root)["engines"]["eng-a"]
            self.assertEqual(saved["preset_meta"]["preset_id"], "example-model-a/workstation-512k-c6")
            self.assertEqual(saved["params"]["ctx_size"], 524288)

            # 6) 场景一键切换：stopped 状态 start=True 调用 mgr.switch；owned 状态 start=True 调用 mgr.restart
            fake_mgr = mock.MagicMock()
            fake_mgr.classify.return_value = ("stopped", None)
            fake_mgr.switch.return_value = {"status": "started", "engine": "eng-a", "stopped": []}
            code_sw, out_sw = engine_presets.switch_engine_preset(
                root, fake_mgr,
                {
                    "engine_id": "eng-a",
                    "preset_id": "example-model-a/monorepo-1m-c2",
                    "expected_revision": 1,
                    "start": True,
                },
                catalog=cat, host_hw=hw,
            )
            self.assertEqual(code_sw, 200)
            self.assertTrue(out_sw["started"])
            self.assertEqual(out_sw["revision"], 2)
            fake_mgr.switch.assert_called_once()
            self.assertIn("max-context = 1048576", tpath.read_text(encoding="utf-8"))
            self.assertIn("prefill-chunk = 512", tpath.read_text(encoding="utf-8"))

            # 已在跑（owned）再切回 512k-c6 → 先以旧 cur_spec 调 mgr.stop 满足 P1 指纹核验，再写盘并调 mgr.start
            fake_mgr.reset_mock()
            fake_mgr.classify.return_value = ("owned", 12345)
            fake_mgr.stop.return_value = {"status": "stopped", "engine": "eng-a"}
            fake_mgr.start.return_value = {"status": "started", "engine": "eng-a"}
            code_sw2, out_sw2 = engine_presets.switch_engine_preset(
                root, fake_mgr,
                {
                    "engine_id": "eng-a",
                    "preset_id": "example-model-a/workstation-512k-c6",
                    "expected_revision": 2,
                    "start": True,
                },
                catalog=cat, host_hw=hw,
            )
            self.assertEqual(code_sw2, 200)
            self.assertEqual(out_sw2["lifecycle"]["status"], "started")
            fake_mgr.stop.assert_called_once()
            fake_mgr.start.assert_called_once()
            stop_spec = fake_mgr.stop.call_args.args[1]
            start_spec = fake_mgr.start.call_args.args[1]
            self.assertEqual(stop_spec["preset_meta"]["preset_id"], "example-model-a/monorepo-1m-c2")
            self.assertEqual(start_spec["preset_meta"]["preset_id"], "example-model-a/workstation-512k-c6")

            # 跨模型错配 → 422 preset_model_mismatch
            with self.assertRaises(engine_presets.PresetError) as ctx_mm:
                engine_presets.switch_engine_preset(
                    root, fake_mgr,
                    {
                        "engine_id": "eng-a",
                        "preset_id": "example-model-b/workstation-512k-c6",
                        "expected_revision": 3,
                        "start": False,
                    },
                    catalog=cat, host_hw=hw,
                )
            self.assertEqual(ctx_mm.exception.code, "preset_model_mismatch")

    def test_http_endpoints_and_engine_removal_cleans_tuning_conf(self):
        cat = _synthetic_catalog()
        hw = {"host_ram_mib": 65536, "gpu_vram_mib": 32607, "gpu_name": "SynthGPU", "gpu_present": True}
        fx = GatewayFixture()
        try:
            with mock.patch.object(engine_presets, "load_catalog", return_value=cat), \
                    mock.patch.object(engine_presets, "detect_host_hardware", return_value=hw):
                # GET /admin/engines/presets
                st, body, hdrs = _http_json(f"{fx.base_url}/admin/engines/presets?adapter=atlasinfer")
                self.assertEqual(st, 200)
                self.assertEqual(hdrs.get("Cache-Control"), "no-store")
                self.assertEqual(len(body["presets"]), 3)

                # GET /admin/engines/presets/<preset_id>（含斜杠与模型名默认解析）
                st2, detail, _ = _http_json(
                    f"{fx.base_url}/admin/engines/presets/example-model-a/workstation-512k-c6"
                )
                self.assertEqual(st2, 200)
                self.assertEqual(detail["preset"]["scenario"], "model_a_512k_c6")

                st3, notfound, _ = _http_json(f"{fx.base_url}/admin/engines/presets/no-such-preset")
                self.assertEqual(st3, 404)
                self.assertEqual(notfound["error"], "unknown_preset_id")

                # POST /admin/engines/presets/plan
                st4, plan, _ = _http_json(
                    f"{fx.base_url}/admin/engines/presets/plan",
                    method="POST",
                    body={"preset_id": "example-model-a/monorepo-1m-c2", "host_ram_gib": 64, "gpu_vram_gib": 32},
                )
                self.assertEqual(st4, 200)
                self.assertTrue(plan["ok"])
                self.assertIn("prefill-chunk = 512", plan["tuning_ini"])

                # POST /admin/engines/presets/import + switch + PUT 删除引擎触发 tuning.conf 清理
                model_dir = fx.root / "m"
                cache_dir = fx.root / "c"
                model_dir.mkdir(parents=True)
                model_file = model_dir / "m.ninfer"
                model_file.write_bytes(b"synth")

                st5, imp, _ = _http_json(
                    f"{fx.base_url}/admin/engines/presets/import",
                    method="POST",
                    body={
                        "expected_revision": 0,
                        "preset_id": "example-model-a/workstation-512k-c6",
                        "engine_id": "eng-http",
                        "model_path": str(model_file),
                        "cache_dir": str(cache_dir),
                        "device": "GPU-00000000-0000-0000-0000-000000000000",
                        "port": 18090,
                        "admin_port": 18091,
                    },
                )
                self.assertEqual(st5, 200, imp)
                tpath = Path(imp["tuning_path"])
                self.assertTrue(tpath.is_file())

                # switch（start=False）
                st6, sw, _ = _http_json(
                    f"{fx.base_url}/admin/engines/presets/switch",
                    method="POST",
                    body={
                        "engine_id": "eng-http",
                        "preset_id": "example-model-a/monorepo-1m-c2",
                        "expected_revision": 1,
                        "start": False,
                    },
                )
                self.assertEqual(st6, 200, sw)
                self.assertEqual(sw["revision"], 2)
                self.assertIn("max-context = 1048576", tpath.read_text(encoding="utf-8"))

                # PUT /admin/engines 移除引擎 → 幂等清理受管 tuning.conf
                st7, del_res, _ = _http_json(
                    f"{fx.base_url}/admin/engines",
                    method="PUT",
                    body={"expected_revision": 2, "engines": {}},
                )
                self.assertEqual(st7, 200, del_res)
                self.assertFalse(tpath.exists())
        finally:
            fx.stop()
            fx.cleanup()

    def test_cli_preset_subcommands(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            cat_file = Path(td) / "cat.json"
            cat_file.write_text(json.dumps(_synthetic_catalog()), encoding="utf-8")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = engine_presets.cmd_preset(["--catalog", str(cat_file), "list", "--json"], root)
            self.assertEqual(rc, 0)
            self.assertEqual(len(json.loads(buf.getvalue())["presets"]), 3)

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = engine_presets.cmd_preset(["--catalog", str(cat_file), "validate", "--json"], root)
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(buf.getvalue())["ok"])

            # 32 GiB RAM plan 阻塞返回退出码 2
            buf, err = io.StringIO(), io.StringIO()
            with redirect_stdout(buf), redirect_stderr(err):
                rc = engine_presets.cmd_preset(
                    ["--catalog", str(cat_file), "plan", "example-model-b/workstation-512k-c6",
                     "--ram-gib", "32", "--vram-gib", "32", "--json"],
                    root,
                )
            self.assertEqual(rc, 2)
            self.assertFalse(json.loads(buf.getvalue())["ok"])

            # render --out 写出 0600，二次未 --overwrite 返回退出码 5
            out_conf = Path(td) / "rendered.conf"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = engine_presets.cmd_preset(
                    ["--catalog", str(cat_file), "render", "example-model-a/monorepo-1m-c2",
                     "--ram-gib", "64", "--vram-gib", "32", "--out", str(out_conf)],
                    root,
                )
            self.assertEqual(rc, 0)
            self.assertEqual(stat.S_IMODE(os.lstat(out_conf).st_mode), 0o600)
            err = io.StringIO()
            with redirect_stderr(err):
                rc_dup = engine_presets.cmd_preset(
                    ["--catalog", str(cat_file), "render", "example-model-a/monorepo-1m-c2",
                     "--ram-gib", "64", "--vram-gib", "32", "--out", str(out_conf)],
                    root,
                )
            self.assertEqual(rc_dup, 5)


if __name__ == "__main__":
    unittest.main()
