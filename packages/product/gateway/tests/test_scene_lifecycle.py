"""PR #271 模式预设管理（自定义模式）与场景一键启停 / 原子切换状态机全量测试（0.1.79）。

单测夹具严格遵循脱敏红线：使用合成 example-model-a / example-model-b 目录与假 GPU UUID。
"""
from __future__ import annotations

import io
import json
import os
import stat
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from atlasfabric_gateway import config, engine_presets, engines, launch_txn, scene_ops
from tests._harness import GatewayFixture
from tests.test_engine_presets import _http_json, _synthetic_catalog


class _FakeMgr:
    """可控进程内假 EngineManager：追踪运行容器、标签、故障注入与阻塞栅栏。"""

    def __init__(self, root: Path):
        self.root = root
        self.running: dict[str, dict] = {}
        self.launch_fp: dict[str, str] = {}
        self.labels: dict[str, dict[str, str | None]] = {}
        self.fail_start_for: set[str] = set()
        self.fail_start_once: set[str] = set()
        self.sticky_stop_for: set[str] = set()
        self.stop_gate: threading.Event | None = None
        self.stop_entered: threading.Event | None = None
        self.events: list[tuple[str, str]] = []
        self.store = mock.MagicMock()
        self.store.get_sleeping.return_value = None

    def classify(self, eid: str, spec: dict) -> tuple[str, int | None]:
        if eid in self.running:
            return "owned", 4242
        return "stopped", None

    def inspect_preset_labels(self, eid: str) -> dict[str, str | None]:
        return dict(self.labels.get(eid) or {"preset_id": None, "preset_fingerprint": None})

    def view(self, engines_map: dict) -> dict:
        out = {}
        for eid in engines_map:
            if eid in self.running:
                out[eid] = {"ownership": "owned", "health": "healthy"}
            else:
                out[eid] = {"ownership": "stopped", "health": None}
        return {"engines": out}

    def gpu_view(self, engines_map: dict) -> dict:
        return {
            "mode": "active" if self.running else "idle",
            "vram_used_mb": 28000 if self.running else 1200,
            "vram_total_mb": 32607,
            "util_pct": 12 if self.running else 0,
        }

    def start(self, eid: str, spec: dict) -> dict:
        self.events.append(("start", eid))
        if eid in self.fail_start_once:
            self.fail_start_once.discard(eid)
            raise engines.EngineOpError(f"synthetic start failure once: {eid}", code="start_failed", http=500)
        if eid in self.fail_start_for:
            raise engines.EngineOpError(f"synthetic start failure: {eid}", code="start_failed", http=500)
        pm = spec.get("preset_meta") or {}
        self.running[eid] = spec
        self.launch_fp[eid] = launch_txn.canonical_fingerprint(spec)
        self.labels[eid] = {
            "preset_id": pm.get("active_preset_id") or pm.get("preset_id"),
            "preset_fingerprint": pm.get("preset_fingerprint"),
        }
        return {"engine_id": eid, "started": True}

    def stop(self, eid: str, spec: dict) -> dict:
        self.events.append(("stop", eid))
        if self.stop_entered is not None:
            self.stop_entered.set()
        if self.stop_gate is not None:
            self.stop_gate.wait(timeout=5.0)
        # 严格模拟 P1 managed_reclaim 的 canonical_fingerprint 强核验（0.1.80 回归钉）：
        # 若 mgr.start() 之后 engines.json 被静默改动，stop 必须拒绝（409 pending_reclaim）。
        expected_fp = self.launch_fp.get(eid)
        if expected_fp is not None and launch_txn.canonical_fingerprint(spec) != expected_fp:
            raise engines.EngineOpError(
                "受管对象声明规范化指纹与记录/entry 不一致——零信号阻断不猜",
                code="pending_reclaim",
                http=409,
            )
        if eid in self.sticky_stop_for:
            return {"engine_id": eid, "stopped": False}
        self.running.pop(eid, None)
        self.launch_fp.pop(eid, None)
        self.labels.pop(eid, None)
        return {"engine_id": eid, "stopped": True}


def _seed_two_engines(root: Path, td: Path, cat: dict) -> tuple[Path, Path]:
    """在临时 root 中导入 example-model-a 与 example-model-b 两台同 GPU 独占受管引擎。"""
    hw = {"host_ram_mib": 62 * 1024, "gpu_vram_mib": 32607, "gpu_name": "Synthetic 32G",
          "gpu_present": True, "gpu_signal": "nvidia-smi"}
    m_a_dir = td / "models-a"
    m_b_dir = td / "models-b"
    m_a_dir.mkdir(parents=True, exist_ok=True)
    m_b_dir.mkdir(parents=True, exist_ok=True)
    m_a = m_a_dir / "model-a.ninfer"
    m_b = m_b_dir / "model-b.ninfer"
    m_a.write_bytes(b"synthetic-a")
    m_b.write_bytes(b"synthetic-b")
    c_a = td / "cache-a"
    c_b = td / "cache-b"
    c_a.mkdir(parents=True, exist_ok=True)
    c_b.mkdir(parents=True, exist_ok=True)
    (c_a / "spill-marker.bin").write_bytes(b"keep-a")
    (c_b / "spill-marker.bin").write_bytes(b"keep-b")

    rev = config.read_engines(root)["revision"]
    _, r1 = engine_presets.import_preset(
        root,
        {
            "expected_revision": rev,
            "preset_id": "example-model-a/workstation-512k-c6",
            "engine_id": "eng-a",
            "model_path": str(m_a),
            "cache_dir": str(c_a),
            "device": {"uuid": "GPU-SYNTH-0000-0000"},
            "port": 19100,
            "admin_port": 19101,
            "dry_run": False,
        },
        catalog=cat,
        host_hw=hw,
    )
    _, _ = engine_presets.import_preset(
        root,
        {
            "expected_revision": r1["revision"],
            "preset_id": "example-model-b/workstation-512k-c6",
            "engine_id": "eng-b",
            "model_path": str(m_b),
            "cache_dir": str(c_b),
            "device": {"uuid": "GPU-SYNTH-0000-0000"},
            "port": 19102,
            "admin_port": 19103,
            "dry_run": False,
        },
        catalog=cat,
        host_hw=hw,
    )
    return c_a, c_b


class CustomPresetsAndSceneOpsTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.base = Path(self.td.name)
        self.root = self.base / "af-root"
        config._ensure_layout(self.root)
        self.cat = _synthetic_catalog()
        self.hw = {"host_ram_mib": 62 * 1024, "gpu_vram_mib": 32607, "gpu_name": "Synthetic 32G",
                   "gpu_present": True, "gpu_signal": "nvidia-smi"}

    def tearDown(self):
        self.td.cleanup()

    def test_custom_preset_save_validate_and_delete_in_use(self):
        c_a, _ = _seed_two_engines(self.root, self.base, self.cat)
        self.assertTrue((c_a / "spill-marker.bin").is_file())

        # 保存合法自定义模式 → 0600 落盘 + resolve 可查
        code, res = engine_presets.save_custom_preset(
            self.root,
            {
                "target": "example-model-a/deep-512k-c4",
                "base_preset_id": "example-model-a/workstation-512k-c6",
                "max_concurrency": 4,
                "tuning": {"kv-page-budget": 7168},
            },
            catalog=self.cat,
            host_hw=self.hw,
        )
        self.assertEqual(code, 200)
        pid = res["preset"]["preset_id"]
        self.assertEqual(pid, "custom:example-model-a/deep-512k-c4")
        saved_path = Path(res["path"])
        self.assertEqual(stat.S_IMODE(os.lstat(saved_path).st_mode), 0o600)
        self.assertEqual(res["preset"]["tuning"]["max-concurrency"], 4)
        self.assertEqual(res["preset"]["tuning"]["kv-page-budget"], 7168)
        self.assertEqual(len(res["preset"]["preset_fingerprint"]), 64)

        # resolve_preset 与 list_presets 均可看到该自定义模式
        p_res, _, _ = engine_presets.resolve_preset(pid, catalog=self.cat, root=self.root)
        self.assertEqual(p_res["preset_id"], pid)
        listed = engine_presets.list_presets(catalog=self.cat, root=self.root)
        self.assertEqual(len(listed["custom_presets"]), 1)

        # 禁止键 & 能力互斥（BS>8 且未设 spec=none）& 内存不足一律拦截
        with self.assertRaises(engine_presets.PresetError) as ctx_forb:
            engine_presets.save_custom_preset(
                self.root,
                {"target": "example-model-a/bad-key", "tuning": {"admin-token": "leak"}},
                catalog=self.cat, host_hw=self.hw,
            )
        self.assertEqual(ctx_forb.exception.code, "forbidden_tuning_key")

        with self.assertRaises(engine_presets.PresetError) as ctx_cap:
            engine_presets.save_custom_preset(
                self.root,
                {"target": "example-model-a/bad-dflash", "max_concurrency": 12},
                catalog=self.cat, host_hw=self.hw,
            )
        self.assertEqual(ctx_cap.exception.code, "unsupported_model_capability")

        with self.assertRaises(engine_presets.PresetError) as ctx_ram:
            engine_presets.save_custom_preset(
                self.root,
                {"target": "example-model-a/bad-ram", "host_ram_gib": 16},
                catalog=self.cat, host_hw=self.hw,
            )
        self.assertEqual(ctx_ram.exception.code, "insufficient_host_ram")

        # 切换 eng-a 到自定义模式后，删除应返 409 preset_in_use
        mgr = _FakeMgr(self.root)
        sm = scene_ops.SceneManager(self.root, mgr)
        st, job = sm.switch_scene(
            {"target_scene_id": "eng-a@custom:deep-512k-c4", "wait": True},
            catalog=self.cat, host_hw=self.hw,
        )
        self.assertEqual(st, 200)
        self.assertEqual(job["stage"], "committed")

        with self.assertRaises(engine_presets.PresetError) as ctx_use:
            engine_presets.delete_custom_preset(self.root, pid)
        self.assertEqual(ctx_use.exception.http, 409)
        self.assertEqual(ctx_use.exception.code, "preset_in_use")

        # 切回内置模式后，可成功删除自定义模式
        st2, job2 = sm.switch_scene(
            {"target_scene_id": "eng-a@workstation-512k-c6", "wait": True},
            catalog=self.cat, host_hw=self.hw,
        )
        self.assertEqual(st2, 200)
        self.assertEqual(job2["stage"], "committed")
        dcode, dres = engine_presets.delete_custom_preset(self.root, pid)
        self.assertEqual(dcode, 200)
        self.assertEqual(dres["deleted"], pid)

    def test_scene_start_idempotent_occupied_stop_and_cache_preserved(self):
        c_a, c_b = _seed_two_engines(self.root, self.base, self.cat)
        mgr = _FakeMgr(self.root)
        sm = scene_ops.SceneManager(self.root, mgr)

        # 1) 冷启动 eng-a@workstation-512k-c6
        code, job = sm.start_scene(
            {"scene_id": "eng-a@workstation-512k-c6", "wait": True},
            catalog=self.cat, host_hw=self.hw,
        )
        self.assertEqual(code, 200)
        self.assertEqual(job["stage"], "committed")
        self.assertIn("eng-a", mgr.running)

        # scene-job 0600 落盘可读
        jfile = self.root / "scene-jobs" / f"job-{job['job_id']}.json"
        self.assertEqual(stat.S_IMODE(os.lstat(jfile).st_mode), 0o600)
        self.assertEqual(scene_ops.read_scene_job(self.root, job["job_id"])["stage"], "committed")

        # 2) 再次启动相同模式 → 幂等 200 already_running
        c2, r2 = sm.start_scene(
            {"scene_id": "eng-a@workstation-512k-c6", "wait": True},
            catalog=self.cat, host_hw=self.hw,
        )
        self.assertEqual(c2, 200)
        self.assertEqual(r2["status"], "already_running")

        # 3) 启动同 GPU 另一模型 eng-b → 409 gpu_occupied_by_engine（不静默杀他机）
        with self.assertRaises(engine_presets.PresetError) as ctx_occ:
            sm.start_scene(
                {"scene_id": "eng-b@workstation-512k-c6", "wait": True},
                catalog=self.cat, host_hw=self.hw,
            )
        self.assertEqual(ctx_occ.exception.http, 409)
        self.assertEqual(ctx_occ.exception.code, "gpu_occupied_by_engine")
        self.assertEqual(ctx_occ.exception.extra["holder_engine_id"], "eng-a")

        # 4) 漂移检测：运行标签与 engines.json 一致 → drift=False；改 fingerprint 后 → drift=True
        st_clean = sm.scenes_status(catalog=self.cat, host_hw=self.hw)
        self.assertFalse(st_clean["active_scene"]["drift"])
        mgr.labels["eng-a"]["preset_fingerprint"] = "0" * 64
        st_drift = sm.scenes_status(catalog=self.cat, host_hw=self.hw)
        self.assertTrue(st_drift["active_scene"]["drift"])

        # 5) 一键停止 --active：释放容器，完整保留 /cache 与 0600 tuning.conf
        c_stop, r_stop = sm.stop_scene({"active": True, "wait": True})
        self.assertEqual(c_stop, 200)
        self.assertEqual(r_stop["stage"], "committed")
        self.assertEqual(mgr.running, {})
        self.assertTrue((c_a / "spill-marker.bin").is_file())
        self.assertTrue((c_b / "spill-marker.bin").is_file())
        self.assertTrue(engine_presets.managed_tuning_conf_path(self.root, "eng-a").is_file())

        # 6) 再次 stop → 幂等 200 already_stopped
        c_stop2, r_stop2 = sm.stop_scene({"active": True, "wait": True})
        self.assertEqual(c_stop2, 200)
        self.assertEqual(r_stop2["status"], "already_stopped")

        # 7) 未证实释租 → pending_reclaim (409)
        mgr.running["eng-a"] = config.read_engines(self.root)["engines"]["eng-a"]
        mgr.sticky_stop_for.add("eng-a")
        c_pr, r_pr = sm.stop_scene({"engine_id": "eng-a", "wait": True})
        self.assertEqual(c_pr, 409)
        self.assertEqual(r_pr["stage"], "failed")
        self.assertEqual(r_pr["error"]["code"], "pending_reclaim")

    def test_cross_model_switch_single_flight_idempotency_and_rollback(self):
        c_a, c_b = _seed_two_engines(self.root, self.base, self.cat)
        mgr = _FakeMgr(self.root)
        sm = scene_ops.SceneManager(self.root, mgr)

        # 启动 eng-a 512K
        sm.start_scene({"scene_id": "eng-a@workstation-512k-c6", "wait": True},
                       catalog=self.cat, host_hw=self.hw)

        # 1) 同模型切模式 eng-a 512K → 1M
        code1, job1 = sm.switch_scene(
            {"target_scene_id": "eng-a@monorepo-1m-c2", "request_id": "req-same-1", "wait": True},
            catalog=self.cat, host_hw=self.hw,
        )
        self.assertEqual(code1, 200)
        self.assertEqual(job1["transition_kind"], "same_model_mode")
        self.assertEqual(job1["stage"], "committed")
        # 0.1.80 回归断言：last_verified_preset_id 落独立 0600 sidecar 账本，
        # engines.json 启动后指纹恒等于 launch_fp（不触发 P1 pending_reclaim）
        vpath = self.root / "presets" / "verified.json"
        self.assertEqual(stat.S_IMODE(os.lstat(vpath).st_mode), 0o600)
        self.assertEqual(
            scene_ops.read_verified_presets(self.root)["eng-a"]["last_verified_preset_id"],
            "example-model-a/monorepo-1m-c2",
        )
        st_after = sm.scenes_status(catalog=self.cat, host_hw=self.hw)
        eng_a_row = next(e for e in st_after["engines"] if e["engine_id"] == "eng-a")
        self.assertEqual(eng_a_row["last_verified_preset_id"], "example-model-a/monorepo-1m-c2")
        self.assertEqual(
            launch_txn.canonical_fingerprint(config.read_engines(self.root)["engines"]["eng-a"]),
            mgr.launch_fp["eng-a"],
        )

        # 2) request_id 幂等复用与不同载荷冲突 409
        c_dup, j_dup = sm.switch_scene(
            {"target_scene_id": "eng-a@monorepo-1m-c2", "request_id": "req-same-1", "wait": True},
            catalog=self.cat, host_hw=self.hw,
        )
        self.assertEqual(c_dup, 200)
        self.assertEqual(j_dup["job_id"], job1["job_id"])

        with self.assertRaises(engine_presets.PresetError) as ctx_idem:
            sm.switch_scene(
                {"target_scene_id": "eng-b@workstation-512k-c6", "request_id": "req-same-1"},
                catalog=self.cat, host_hw=self.hw,
            )
        self.assertEqual(ctx_idem.exception.http, 409)
        self.assertEqual(ctx_idem.exception.code, "idempotency_conflict")

        # 3) 跨模型独占热切换 + 同 GPU 单飞互斥测试
        mgr.stop_gate = threading.Event()
        mgr.stop_entered = threading.Event()
        c_async, j_async = sm.switch_scene(
            {"target_scene_id": "eng-b@workstation-512k-c6", "wait": False},
            catalog=self.cat, host_hw=self.hw,
        )
        self.assertEqual(c_async, 202)
        self.assertTrue(mgr.stop_entered.wait(timeout=3.0))

        # 在途并发请求必须被单飞互斥拒绝 409 scene_transition_in_progress
        with self.assertRaises(engine_presets.PresetError) as ctx_sf:
            sm.switch_scene(
                {"target_scene_id": "eng-a@workstation-512k-c6", "wait": False},
                catalog=self.cat, host_hw=self.hw,
            )
        self.assertEqual(ctx_sf.exception.http, 409)
        self.assertEqual(ctx_sf.exception.code, "scene_transition_in_progress")
        self.assertEqual(ctx_sf.exception.extra["in_flight_job_id"], j_async["job_id"])

        # 放行完成跨模型切换
        mgr.stop_gate.set()
        mgr.stop_gate = None
        mgr.stop_entered = None
        ev = sm._events[j_async["job_id"]]
        self.assertTrue(ev.wait(timeout=5.0))
        final_b = sm.scene_job_snapshot(j_async["job_id"])
        self.assertEqual(final_b["transition_kind"], "cross_model_exclusive")
        self.assertEqual(final_b["stage"], "committed")
        self.assertEqual(list(mgr.running.keys()), ["eng-b"])
        self.assertTrue((c_a / "spill-marker.bin").is_file())
        self.assertTrue((c_b / "spill-marker.bin").is_file())

        # 4) 自动回滚（eng-b → eng-a 启动失败 → 自动恢复 eng-b → rolled_back）
        old_a_conf = engine_presets.managed_tuning_conf_path(self.root, "eng-a").read_text(encoding="utf-8")
        mgr.fail_start_for.add("eng-a")
        c_rb, j_rb = sm.switch_scene(
            {"target_scene_id": "eng-a@workstation-512k-c6", "auto_rollback": True, "wait": True},
            catalog=self.cat, host_hw=self.hw,
        )
        self.assertEqual(c_rb, 500)
        self.assertEqual(j_rb["stage"], "rolled_back")
        self.assertEqual(list(mgr.running.keys()), ["eng-b"])
        self.assertEqual(
            engine_presets.managed_tuning_conf_path(self.root, "eng-a").read_text(encoding="utf-8"),
            old_a_conf,
        )

        # 5) 回滚也失败 → rollback_failed 显式留证
        mgr.fail_start_for.add("eng-b")
        c_rbf, j_rbf = sm.switch_scene(
            {"target_scene_id": "eng-a@workstation-512k-c6", "auto_rollback": True, "wait": True},
            catalog=self.cat, host_hw=self.hw,
        )
        self.assertEqual(c_rbf, 500)
        self.assertEqual(j_rbf["stage"], "rollback_failed")
        self.assertIn("error", j_rbf["rollback_detail"])

    def test_engines_inspect_preset_labels_and_argv(self):
        mgr = engines.EngineManager(self.root)
        fake_res = mock.MagicMock(
            returncode=0,
            stdout=json.dumps({"af.preset_id": "example-model-a/workstation-512k-c6",
                               "af.preset_fingerprint": "a" * 64}),
        )
        with mock.patch.object(mgr, "_docker", return_value=fake_res):
            lbl = mgr.inspect_preset_labels("eng-a")
        self.assertEqual(lbl["preset_id"], "example-model-a/workstation-512k-c6")
        self.assertEqual(lbl["preset_fingerprint"], "a" * 64)

        # docker 异常时永不抛错
        with mock.patch.object(mgr, "_docker", side_effect=OSError("no docker")):
            lbl_err = mgr.inspect_preset_labels("eng-a")
        self.assertEqual(lbl_err, {"preset_id": None, "preset_fingerprint": None})


class SceneHttpAndCliIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        self.td = tempfile.TemporaryDirectory()
        self.base = Path(self.td.name)

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()
        self.td.cleanup()

    def test_http_custom_presets_and_scene_endpoints(self):
        cat = _synthetic_catalog()
        hw = {"host_ram_mib": 65536, "gpu_vram_mib": 32607, "gpu_name": "SynthGPU",
              "gpu_present": True, "gpu_signal": "nvidia-smi"}
        with mock.patch.object(engine_presets, "load_catalog", return_value=cat), \
                mock.patch.object(engine_presets, "detect_host_hardware", return_value=hw):
            # 1) GET /admin/engines/scenes/status
            code, st, hdrs = _http_json(f"{self.gw.base_url}/admin/engines/scenes/status")
            self.assertEqual(code, 200)
            self.assertEqual(hdrs.get("Cache-Control"), "no-store")
            self.assertIn("engines", st)
            self.assertIn("host", st)

            # 2) POST /admin/engines/presets/custom
            code_save, saved, _ = _http_json(
                f"{self.gw.base_url}/admin/engines/presets/custom",
                method="POST",
                body={
                    "target": "example-model-a/ci-custom-c4",
                    "base_preset_id": "example-model-a/workstation-512k-c6",
                    "max_concurrency": 4,
                    "host_ram_gib": 64,
                    "gpu_vram_gib": 32,
                },
            )
            self.assertEqual(code_save, 200)
            self.assertEqual(saved["preset"]["preset_id"], "custom:example-model-a/ci-custom-c4")

            # GET /admin/engines/presets/custom
            c_list, ldata, _ = _http_json(f"{self.gw.base_url}/admin/engines/presets/custom")
            self.assertEqual(c_list, 200)
            self.assertEqual(len(ldata["custom_presets"]), 1)

            # DELETE /admin/engines/presets/custom/<id>
            c_del, ddata, _ = _http_json(
                f"{self.gw.base_url}/admin/engines/presets/custom/custom:example-model-a/ci-custom-c4",
                method="DELETE",
            )
            self.assertEqual(c_del, 200)
            self.assertEqual(ddata["deleted"], "custom:example-model-a/ci-custom-c4")

            # 3) GET /admin/engines/scenes/jobs/<bad> → 404 unknown_scene_job（防目录穿越）
            c_job, jdata, _ = _http_json(f"{self.gw.base_url}/admin/engines/scenes/jobs/..%2fetc")
            self.assertEqual(c_job, 404)
            self.assertEqual(jdata["error"], "unknown_scene_job")

            # 4) POST /admin/engines/scenes/stop（无活跃引擎 → 200 already_stopped）
            c_stop, sdata, _ = _http_json(
                f"{self.gw.base_url}/admin/engines/scenes/stop",
                method="POST",
                body={"active": True},
            )
            self.assertEqual(c_stop, 200)
            self.assertEqual(sdata["status"], "already_stopped")

            # 5) CLI scene status/list/job 离线与在线测试
            out_buf = io.StringIO()
            with redirect_stdout(out_buf):
                rc = scene_ops.cmd_scene(["--port", str(self.gw.port), "status", "--json"], self.gw.root)
            self.assertEqual(rc, 0)
            parsed = json.loads(out_buf.getvalue())
            self.assertIsNone(parsed["active_scene"])

            # CLI preset save + delete
            out2, err2 = io.StringIO(), io.StringIO()
            with redirect_stdout(out2), redirect_stderr(err2):
                rc_s = engine_presets.cmd_preset(
                    [
                        "save", "example-model-a/cli-test-c4",
                        "--from", "example-model-a/workstation-512k-c6",
                        "--concurrency", "4", "--ram-gib", "64", "--vram-gib", "32", "--json",
                    ],
                    self.gw.root,
                )
            self.assertEqual(rc_s, 0, err2.getvalue())
            self.assertEqual(json.loads(out2.getvalue())["preset"]["preset_id"],
                             "custom:example-model-a/cli-test-c4")

            out3 = io.StringIO()
            with redirect_stdout(out3):
                rc_d = engine_presets.cmd_preset(
                    ["delete", "custom:example-model-a/cli-test-c4", "--json"],
                    self.gw.root,
                )
            self.assertEqual(rc_d, 0)
            self.assertTrue(json.loads(out3.getvalue())["ok"])


if __name__ == "__main__":
    unittest.main()
