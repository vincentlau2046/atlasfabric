"""AtlasFabric 场景一键启停与原子切换状态机、异步任务账本、同 GPU 单飞互斥与 CLI 入口（PR #271 / 0.1.79）。

规格事实源：docs/sdd/2027-01-02-atlasinfer-model-presets-and-cli/scene-lifecycle-contract.md
- 领域模型：scene_id = <engine_id>@<mode_name>（单引擎模型可简写 <preset_id>）
- 状态机：preflight → draining_source → releasing_lease → applying_preset →
          starting_target → verifying_ready → committed（失败可自动 rolling_back → rolled_back / rollback_failed）
- 同 GPU 单飞互斥（409 scene_transition_in_progress）+ 15min request_id 幂等（409 idempotency_conflict）
- 异步账本：<root>/scene-jobs/job-<16hex>.json（0600 O_NOFOLLOW 原子写，支持断线续查）

依赖纪律：纯标准库，严禁反向 import server（server/engine_handlers → 本模块单向）。
"""
from __future__ import annotations

import argparse
import copy
import datetime as _dt
import hashlib
import json
import os
import re
import secrets
import stat
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import config, connect, engine_presets, rsi_diagnostics

TERMINAL_STAGES = frozenset({"committed", "rolled_back", "failed", "rollback_failed"})
_JOB_ID_RE = re.compile(r"^[0-9a-f]{16}$")
_IDEMPOTENCY_TTL_S = 15 * 60.0


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _scene_jobs_dir(root: Path) -> Path:
    return Path(root) / "scene-jobs"


def _verified_ledger_path(root: Path) -> Path:
    return Path(root) / "presets" / "verified.json"


def read_verified_presets(root: Path) -> dict[str, dict[str, Any]]:
    """只读读取 <root>/presets/verified.json（记录每引擎最近核验通过的 preset_id，不写 engines.json 防漂移）。"""
    p = _verified_ledger_path(root)
    try:
        st = os.lstat(p)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return {}
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _scene_job_path(root: Path, job_id: str) -> Path:
    if not isinstance(job_id, str) or not _JOB_ID_RE.fullmatch(job_id):
        raise engine_presets.PresetError("unknown_scene_job", f"非法 job_id：{job_id!r}", http=404, exit_code=2)
    return _scene_jobs_dir(root) / f"job-{job_id}.json"


def _write_json_0600_atomic(path: Path, data: dict[str, Any]) -> None:
    engine_presets.write_tuning_conf_atomic(
        path, json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    )


def read_scene_job(root: Path, job_id: str) -> dict[str, Any] | None:
    if not isinstance(job_id, str) or not _JOB_ID_RE.fullmatch(job_id):
        return None
    p = _scene_jobs_dir(root) / f"job-{job_id}.json"
    try:
        st = os.lstat(p)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return None
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def list_scene_jobs(root: Path, *, limit: int = 20) -> list[dict[str, Any]]:
    d = _scene_jobs_dir(root)
    if not d.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for p in d.glob("job-*.json"):
        try:
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                continue
            j = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(j, dict) and isinstance(j.get("job_id"), str):
                rows.append(j)
        except (OSError, ValueError):
            continue
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return rows[:limit]


def _gpu_key_of(spec: dict[str, Any]) -> str:
    dev = spec.get("device")
    if isinstance(dev, dict):
        if isinstance(dev.get("uuid"), str) and dev["uuid"].strip():
            return dev["uuid"].strip()
        if "index" in dev and dev["index"] is not None:
            return f"index:{dev['index']}"
    return "gpu:default"


def _mode_short_name(preset_id: str | None) -> str | None:
    if not isinstance(preset_id, str) or not preset_id:
        return None
    if preset_id.startswith("custom:"):
        rest = preset_id[len("custom:"):]
        return f"custom:{rest.split('/', 1)[1]}" if "/" in rest else preset_id
    return preset_id.split("/", 1)[1] if "/" in preset_id else preset_id


def _scene_id_of(engine_id: str, preset_id: str | None) -> str:
    short = _mode_short_name(preset_id)
    return f"{engine_id}@{short}" if short else engine_id


def resolve_scene_target(
    root: Path,
    *,
    scene_id: str | None = None,
    preset_id: str | None = None,
    engine_id: str | None = None,
    catalog: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    """解析 (engine_id, engine_spec, preset, model_rec, catalog)。

    支持形态：
    1) scene_id = "<engine_id>@<mode_name>"（mode_name 可为内置名如 monorepo-1m-c2 或 custom:<name>）
    2) preset_id = "<model_id>/<name>" 或 "custom:<model_id>/<name>"（自动定位唯一匹配该模型的受管引擎，或配合 engine_id）
    3) scene_id/engine_id = "<engine_id>"（解析该引擎的 active_preset_id 或模型默认典配）
    """
    cat = catalog if catalog is not None else engine_presets.load_catalog()
    engines_map = config.read_engines(root)["engines"]

    raw_scene = (scene_id or "").strip()
    raw_preset = (preset_id or "").strip()
    raw_engine = (engine_id or "").strip()

    # 1) "<engine_id>@<mode>" 语法
    if raw_scene and "@" in raw_scene:
        e_part, m_part = raw_scene.split("@", 1)
        e_part, m_part = e_part.strip(), m_part.strip()
        if raw_engine and raw_engine != e_part:
            raise engine_presets.PresetError(
                "invalid_preset_schema",
                f"scene_id 引擎 {e_part} 与显式 engine_id {raw_engine} 不一致",
                http=400,
            )
        raw_engine = e_part
        if e_part not in engines_map:
            raise engine_presets.PresetError("no_such_engine", f"未找到引擎：{e_part}", http=404, exit_code=1)
        spec = engines_map[e_part]
        if spec.get("managed_adapter") != "atlasinfer":
            raise engine_presets.PresetError(
                "not_atlasinfer_engine",
                f"引擎 {e_part} 不是 AtlasInfer 受管引擎",
                http=422,
            )
        models = spec.get("models") or []
        if not models:
            raise engine_presets.PresetError("invalid_preset_schema", f"引擎 {e_part} 未声明模型", http=422)
        mid = models[0]
        if m_part.startswith("custom:"):
            c_rest = m_part[len("custom:"):]
            raw_preset = m_part if "/" in c_rest else f"custom:{mid}/{c_rest}"
        elif "/" in m_part:
            raw_preset = m_part
        else:
            raw_preset = f"{mid}/{m_part}"
    elif raw_scene and not raw_preset:
        # 既可能是 <engine_id> 也可能是简写 <preset_id>
        if raw_scene in engines_map:
            raw_engine = raw_engine or raw_scene
        else:
            raw_preset = raw_scene

    # 2) 若已有 raw_preset 但未指定 engine_id → 反查唯一声明该模型的 AtlasInfer 引擎
    if raw_preset:
        preset, model_rec, cat = engine_presets.resolve_preset(raw_preset, catalog=cat, root=root)
        target_model = preset["model_id"]
        if not raw_engine:
            matches = [
                eid for eid, sp in sorted(engines_map.items())
                if isinstance(sp, dict)
                and sp.get("managed_adapter") == "atlasinfer"
                and target_model in (sp.get("models") or [])
            ]
            if not matches:
                raise engine_presets.PresetError(
                    "no_such_engine",
                    f"尚未登记模型 {target_model} 的 AtlasInfer 受管引擎（请先 atlasfabric preset import）",
                    http=404,
                    exit_code=1,
                )
            if len(matches) > 1:
                raise engine_presets.PresetError(
                    "ambiguous_scene_target",
                    f"模型 {target_model} 绑定了多个引擎 {matches}，请用 <engine_id>@<mode> 显式指定",
                    http=400,
                )
            raw_engine = matches[0]
        if raw_engine not in engines_map:
            raise engine_presets.PresetError("no_such_engine", f"未找到引擎：{raw_engine}", http=404, exit_code=1)
        spec = engines_map[raw_engine]
        if spec.get("managed_adapter") != "atlasinfer":
            raise engine_presets.PresetError(
                "not_atlasinfer_engine",
                f"引擎 {raw_engine} 不是 AtlasInfer 受管引擎",
                http=422,
            )
        if target_model not in (spec.get("models") or []):
            raise engine_presets.PresetError(
                "preset_model_mismatch",
                f"典配 {preset['preset_id']} 属于模型 {target_model}，与引擎 {raw_engine} 声明模型 {spec.get('models')} 不一致",
                http=422,
            )
        return raw_engine, spec, preset, model_rec, cat

    # 3) 仅给出 engine_id → 用其 active_preset_id / preset_id 或模型默认典配
    if raw_engine:
        if raw_engine not in engines_map:
            raise engine_presets.PresetError("no_such_engine", f"未找到引擎：{raw_engine}", http=404, exit_code=1)
        spec = engines_map[raw_engine]
        if spec.get("managed_adapter") != "atlasinfer":
            raise engine_presets.PresetError(
                "not_atlasinfer_engine",
                f"引擎 {raw_engine} 不是 AtlasInfer 受管引擎",
                http=422,
            )
        pm = spec.get("preset_meta") if isinstance(spec.get("preset_meta"), dict) else {}
        cand_preset = pm.get("active_preset_id") or pm.get("preset_id")
        if not cand_preset:
            models = spec.get("models") or []
            cand_preset = models[0] if models else ""
        preset, model_rec, cat = engine_presets.resolve_preset(str(cand_preset), catalog=cat, root=root)
        return raw_engine, spec, preset, model_rec, cat

    raise engine_presets.PresetError(
        "invalid_preset_schema",
        "必须提供 scene_id、preset_id 或 engine_id",
        http=400,
    )


class SceneManager:
    """进程级场景启停与原子切换编排器（每 GPU 单飞互斥 + 15 分钟幂等 + 异步账本）。"""

    def __init__(self, root: Path, mgr: Any):
        self.root = Path(root)
        self.mgr = mgr
        self._lock = threading.Lock()
        self._in_flight_by_gpu: dict[str, str] = {}
        self._jobs: dict[str, dict[str, Any]] = {}
        self._events: dict[str, threading.Event] = {}
        self._idempotency: dict[str, tuple[str, str, float]] = {}  # req_id -> (digest, job_id, ts)

    def _classify_safe(self, eid: str, spec: dict[str, Any]) -> tuple[str, Any]:
        if self.mgr is None:
            return "stopped", None
        try:
            return self.mgr.classify(eid, spec)
        except Exception:  # noqa: BLE001
            return "unknown", None

    def _inspect_labels_safe(self, eid: str) -> dict[str, str | None]:
        if self.mgr is None or not hasattr(self.mgr, "inspect_preset_labels"):
            return {"preset_id": None, "preset_fingerprint": None}
        return self.mgr.inspect_preset_labels(eid)

    def _find_gpu_holders(self, engines_map: dict[str, Any], gpu_key: str,
                          *, exclude: str | None = None) -> list[str]:
        holders: list[str] = []
        sleeping = None
        try:
            if self.mgr is not None and hasattr(self.mgr, "store"):
                sleeping = self.mgr.store.get_sleeping()
        except Exception:  # noqa: BLE001
            pass
        for eid, sp in sorted(engines_map.items()):
            if eid == exclude or not isinstance(sp, dict):
                continue
            if sp.get("gpu_role") != "exclusive":
                continue
            if _gpu_key_of(sp) != gpu_key:
                continue
            kind, _ = self._classify_safe(eid, sp)
            if kind == "owned" and eid != sleeping:
                holders.append(eid)
        return holders

    def _persist_job(self, job: dict[str, Any]) -> None:
        job["updated_at"] = _now_iso()
        with self._lock:
            self._jobs[job["job_id"]] = copy.deepcopy(job)
        try:
            _write_json_0600_atomic(_scene_job_path(self.root, job["job_id"]), job)
        except Exception:  # noqa: BLE001 — 账本写失败不崩后台线程
            pass

    def _set_stage(self, job: dict[str, Any], stage: str, *, detail: str | None = None) -> None:
        now = time.monotonic()
        hist = job.setdefault("stages_history", [])
        if hist and hist[-1].get("ended_at") is None:
            hist[-1]["ended_at"] = _now_iso()
            t0 = hist[-1].pop("_t0", None)
            if isinstance(t0, (int, float)):
                hist[-1]["duration_ms"] = int(round((now - t0) * 1000))
        entry: dict[str, Any] = {"stage": stage, "started_at": _now_iso(), "_t0": now}
        if detail:
            entry["detail"] = detail
        if stage in TERMINAL_STAGES:
            entry["ended_at"] = entry["started_at"]
            entry["duration_ms"] = 0
            entry.pop("_t0", None)
            job["finished_at"] = entry["started_at"]
        hist.append(entry)
        job["stage"] = stage
        # 落盘前去掉私有 _t0
        clean = copy.deepcopy(job)
        for h in clean.get("stages_history") or []:
            h.pop("_t0", None)
        self._persist_job(clean)

    def _check_idempotency(self, request_id: str | None, digest: str) -> dict[str, Any] | None:
        if not request_id:
            return None
        now = time.monotonic()
        with self._lock:
            # 清理过期幂等记录
            expired = [k for k, v in self._idempotency.items() if now - v[2] > _IDEMPOTENCY_TTL_S]
            for k in expired:
                self._idempotency.pop(k, None)
            rec = self._idempotency.get(request_id)
            if rec is None:
                return None
            prev_digest, prev_job_id, _ = rec
            if prev_digest != digest:
                raise engine_presets.PresetError(
                    "idempotency_conflict",
                    f"request_id={request_id!r} 已绑定不同参数载荷",
                    http=409,
                    exit_code=4,
                    extra={"job_id": prev_job_id},
                )
            existing = self._jobs.get(prev_job_id) or read_scene_job(self.root, prev_job_id)
            return copy.deepcopy(existing) if existing else None

    def _acquire_gpu_job(self, gpu_key: str, job: dict[str, Any],
                         request_id: str | None, digest: str) -> threading.Event:
        ev = threading.Event()
        with self._lock:
            active_id = self._in_flight_by_gpu.get(gpu_key)
            if active_id is not None:
                cur = self._jobs.get(active_id)
                if cur and cur.get("stage") not in TERMINAL_STAGES:
                    raise engine_presets.PresetError(
                        "scene_transition_in_progress",
                        f"GPU {gpu_key} 存在在途场景任务 {active_id}（阶段 {cur.get('stage')}）",
                        http=409,
                        exit_code=4,
                        extra={"in_flight_job_id": active_id, "stage": cur.get("stage")},
                    )
                self._in_flight_by_gpu.pop(gpu_key, None)
            jid = job["job_id"]
            self._in_flight_by_gpu[gpu_key] = jid
            self._jobs[jid] = copy.deepcopy(job)
            self._events[jid] = ev
            if request_id:
                self._idempotency[request_id] = (digest, jid, time.monotonic())
        return ev

    def _release_gpu_job(self, gpu_key: str, job_id: str) -> None:
        with self._lock:
            if self._in_flight_by_gpu.get(gpu_key) == job_id:
                self._in_flight_by_gpu.pop(gpu_key, None)
            ev = self._events.get(job_id)
            if ev is not None:
                ev.set()

    def _wait_if_requested(self, job_id: str, ev: threading.Event, *,
                           wait: bool, timeout_s: float) -> tuple[int, dict[str, Any]]:
        if not wait:
            snap = self.scene_job_snapshot(job_id)
            return 202, snap
        finished = ev.wait(timeout=max(1.0, float(timeout_s)))
        snap = self.scene_job_snapshot(job_id)
        if not finished:
            return 202, {**snap, "wait_timed_out": True}
        st = snap.get("stage")
        if st == "committed":
            return 200, snap
        if st == "rolled_back":
            return 500, snap
        if st == "rollback_failed":
            return 500, snap
        err = snap.get("error") or {}
        code = int(err.get("http", 500)) if isinstance(err, dict) else 500
        return code, snap

    def scene_job_snapshot(self, job_id: str) -> dict[str, Any]:
        if not isinstance(job_id, str) or not _JOB_ID_RE.fullmatch(job_id):
            raise engine_presets.PresetError("unknown_scene_job", f"非法 job_id：{job_id!r}", http=404, exit_code=2)
        with self._lock:
            live = self._jobs.get(job_id)
            if live is not None:
                return copy.deepcopy(live)
        disk = read_scene_job(self.root, job_id)
        if disk is None:
            raise engine_presets.PresetError("unknown_scene_job", f"未找到场景任务：{job_id}", http=404, exit_code=2)
        return disk

    def scenes_status(self, *, gpu_uuid: str | None = None,
                      catalog: dict[str, Any] | None = None,
                      host_hw: dict[str, Any] | None = None) -> dict[str, Any]:
        """GET /admin/engines/scenes/status：每卡活跃场景、引擎模式列表、零猜测漂移检测与任务态。"""
        cat = catalog if catalog is not None else engine_presets.load_catalog()
        hw = host_hw if host_hw is not None else engine_presets.detect_host_hardware()
        view = config.read_engines(self.root)
        engines_map = view["engines"]
        custom_all = engine_presets.list_custom_presets(self.root)
        gpu_live = None
        rt_engines: dict[str, Any] = {}
        if self.mgr is not None:
            if hasattr(self.mgr, "gpu_view"):
                try:
                    gpu_live = self.mgr.gpu_view(engines_map)
                except Exception:  # noqa: BLE001
                    gpu_live = None
            if hasattr(self.mgr, "view"):
                try:
                    rt_engines = (self.mgr.view(engines_map) or {}).get("engines") or {}
                except Exception:  # noqa: BLE001
                    rt_engines = {}

        engines_out: list[dict[str, Any]] = []
        gpus_map: dict[str, dict[str, Any]] = {}
        active_scene: dict[str, Any] | None = None
        verified_map = read_verified_presets(self.root)

        for eid, sp in sorted(engines_map.items()):
            if not isinstance(sp, dict) or sp.get("managed_adapter") != "atlasinfer":
                continue
            gk = _gpu_key_of(sp)
            if gpu_uuid and gk != gpu_uuid:
                continue
            kind, pid = self._classify_safe(eid, sp)
            pm = sp.get("preset_meta") if isinstance(sp.get("preset_meta"), dict) else {}
            declared_pid = pm.get("active_preset_id") or pm.get("preset_id")
            declared_fp = pm.get("preset_fingerprint")
            ver_rec = verified_map.get(eid) if isinstance(verified_map.get(eid), dict) else {}
            last_verified = ver_rec.get("last_verified_preset_id") or pm.get("last_verified_preset_id")
            labels = self._inspect_labels_safe(eid) if kind == "owned" else {"preset_id": None, "preset_fingerprint": None}
            running_pid = labels.get("preset_id")
            running_fp = labels.get("preset_fingerprint")

            drift = False
            if kind == "owned":
                if declared_fp and running_fp:
                    drift = declared_fp != running_fp
                elif declared_pid and running_pid:
                    drift = declared_pid != running_pid

            models = sp.get("models") or []
            mid = models[0] if models else None
            avail: list[dict[str, Any]] = []
            if mid:
                for p in cat["presets"]:
                    if p.get("model_id") == mid:
                        t = p.get("tuning") or {}
                        r = p.get("resources") or {}
                        avail.append({
                            "preset_id": p["preset_id"],
                            "scene_id": _scene_id_of(eid, p["preset_id"]),
                            "name": p["name"],
                            "display_name": p.get("display_name"),
                            "scenario": p.get("scenario"),
                            "recommended": bool(p.get("recommended")),
                            "custom": False,
                            "max_context": t.get("max-context"),
                            "max_concurrency": t.get("max-concurrency"),
                            "estimated_vram_mib": r.get("estimated_vram_mib"),
                            "vram_free_mib": r.get("vram_free_mib"),
                            "ram_streamed_kv_mib": r.get("ram_streamed_kv_mib", 0),
                            "recommended_host_cache_mib": r.get("recommended_host_cache_mib"),
                            "recommended_disk_kv_gib": r.get("recommended_disk_kv_gib", 64),
                        })
                for cp in custom_all:
                    if cp.get("model_id") == mid:
                        t = cp.get("tuning") or {}
                        r = cp.get("resources") or {}
                        avail.append({
                            "preset_id": cp["preset_id"],
                            "scene_id": _scene_id_of(eid, cp["preset_id"]),
                            "name": cp["name"],
                            "display_name": cp.get("display_name") or cp["name"],
                            "scenario": cp.get("scenario"),
                            "recommended": False,
                            "custom": True,
                            "max_context": t.get("max-context"),
                            "max_concurrency": t.get("max-concurrency"),
                            "estimated_vram_mib": r.get("estimated_vram_mib"),
                            "vram_free_mib": r.get("vram_free_mib"),
                            "ram_streamed_kv_mib": r.get("ram_streamed_kv_mib", 0),
                            "recommended_host_cache_mib": t.get("host-cache-mib"),
                            "recommended_disk_kv_gib": t.get("disk-kv-gib", 64),
                        })

            health_str = None
            if kind == "owned":
                health_str = (rt_engines.get(eid) or {}).get("health")
                if health_str is None and self.mgr is not None and hasattr(self.mgr, "cached_health"):
                    try:
                        health_str = self.mgr.cached_health(eid, sp)
                    except Exception:  # noqa: BLE001
                        health_str = None

            item = {
                "engine_id": eid,
                "model_id": mid,
                "model_display_name": (cat["models"].get(mid) or {}).get("display_name") if mid else None,
                "gpu_key": gk,
                "port": sp.get("port"),
                "admin_port": sp.get("admin_port"),
                "ownership": kind,
                "pid": pid,
                "health": health_str,
                "declared_preset_id": declared_pid,
                "running_preset_id": running_pid,
                "last_verified_preset_id": last_verified,
                "preset_fingerprint": declared_fp,
                "running_preset_fingerprint": running_fp,
                "drift": drift,
                "active_scene_id": _scene_id_of(eid, running_pid or declared_pid) if kind == "owned" else None,
                "available_presets": avail,
            }
            engines_out.append(item)

            g_entry = gpus_map.setdefault(gk, {
                "gpu_key": gk,
                "active_engine_id": None,
                "active_preset_id": None,
                "active_scene_id": None,
                "in_flight_job_id": None,
                "engines": [],
            })
            g_entry["engines"].append(eid)
            if kind == "owned":
                g_entry["active_engine_id"] = eid
                g_entry["active_preset_id"] = running_pid or declared_pid
                g_entry["active_scene_id"] = item["active_scene_id"]
                if active_scene is None:
                    active_scene = {
                        "engine_id": eid,
                        "model_id": mid,
                        "model_display_name": item["model_display_name"],
                        "preset_id": running_pid or declared_pid,
                        "scene_id": item["active_scene_id"],
                        "gpu_key": gk,
                        "health": health_str,
                        "drift": drift,
                    }

        with self._lock:
            active_jobs = [
                copy.deepcopy(self._jobs[jid])
                for jid in self._in_flight_by_gpu.values()
                if jid in self._jobs and self._jobs[jid].get("stage") not in TERMINAL_STAGES
            ]
            for gk, jid in self._in_flight_by_gpu.items():
                if gk in gpus_map and jid in self._jobs and self._jobs[jid].get("stage") not in TERMINAL_STAGES:
                    gpus_map[gk]["in_flight_job_id"] = jid

        recent_jobs = list_scene_jobs(self.root, limit=10)
        return {
            "revision": view["revision"],
            "host": {
                **hw,
                "vram_used_mb": gpu_live.get("vram_used_mb") if isinstance(gpu_live, dict) else None,
                "vram_total_mb": gpu_live.get("vram_total_mb") if isinstance(gpu_live, dict) else None,
                "util_pct": gpu_live.get("util_pct") if isinstance(gpu_live, dict) else None,
                "gpu_mode": gpu_live.get("mode") if isinstance(gpu_live, dict) else "idle",
            },
            "active_scene": active_scene,
            "gpus": list(gpus_map.values()),
            "engines": engines_out,
            "active_jobs": active_jobs,
            "recent_jobs": recent_jobs,
        }

    def _apply_preset_to_engine(
        self,
        engine_id: str,
        preset: dict[str, Any],
        plan: dict[str, Any],
        cat: dict[str, Any],
        *,
        expected_revision: int | None = None,
    ) -> tuple[int, dict[str, Any], dict[str, Any], dict[str, Any], bytes | None]:
        """原子写目标 tuning.conf（0600）并 CAS 更新 engines.json；返回备份供回滚。"""
        view = config.read_engines(self.root)
        cur_rev = view["revision"]
        if expected_revision is not None and expected_revision != cur_rev:
            raise engine_presets.PresetError(
                "revision_conflict",
                f"engines.json 版本已漂移（期望 {expected_revision}，当前 {cur_rev}）",
                http=409,
                exit_code=4,
                extra={"current_revision": cur_rev},
            )
        engines_map = copy.deepcopy(view["engines"])
        if engine_id not in engines_map:
            raise engine_presets.PresetError("no_such_engine", f"未找到引擎：{engine_id}", http=404, exit_code=1)
        old_spec = copy.deepcopy(engines_map[engine_id])
        tuning_path = engine_presets.managed_tuning_conf_path(self.root, engine_id)
        old_conf_bytes: bytes | None = None
        if tuning_path.is_file() and not tuning_path.is_symlink():
            old_conf_bytes = tuning_path.read_bytes()

        af = preset.get("atlasfabric") or {}
        tuning_target = af.get("tuning_mount_target", "/run/atlasinfer/tuning.conf")
        cache_target = af.get("cache_mount_target", "/cache")

        new_spec = copy.deepcopy(old_spec)
        volumes = [
            copy.deepcopy(v) for v in (new_spec.get("volumes") or [])
            if isinstance(v, dict) and v.get("container") != tuning_target
        ]
        model_path = ((new_spec.get("assets") or {}).get("model") or {}).get("path")
        cache_vol = next((v for v in volumes if v.get("container") == cache_target), None)
        if isinstance(model_path, str) and cache_vol and isinstance(cache_vol.get("host"), str):
            if engine_presets._paths_nested(Path(cache_vol["host"]), Path(model_path)) or \
                    engine_presets._paths_nested(Path(cache_vol["host"]), Path(model_path).parent):
                raise engine_presets.PresetError(
                    "cache_dir_nested_with_model",
                    f"持久化缓存目录 {cache_vol['host']} 与模型目录嵌套",
                    http=422,
                )
            if int(plan["resources"].get("disk_kv_gib", 0)) > 0:
                engine_presets._ensure_dir_0700_no_symlink(Path(cache_vol["host"]))

        volumes.append({"host": str(tuning_path), "container": tuning_target, "ro": True})
        new_spec["volumes"] = volumes
        env_map = dict(new_spec.get("env") or {})
        env_map["ATLASINFER_SECRET_CONFIG"] = tuning_target
        new_spec["env"] = env_map
        new_spec["params"] = {
            "ctx_size": int(plan["tuning"].get("max-context", 524288)),
            "batch_size": max(1, int(plan["tuning"].get("prefill-chunk") or 1024)),
        }
        old_pm = old_spec.get("preset_meta") if isinstance(old_spec.get("preset_meta"), dict) else {}
        ver_rec = read_verified_presets(self.root).get(engine_id) or {}
        prev_verified = (
            ver_rec.get("last_verified_preset_id")
            if isinstance(ver_rec, dict) else None
        ) or old_pm.get("last_verified_preset_id")
        fp = engine_presets.preset_fingerprint(plan["tuning_ini"])
        avail_ids = [p["preset_id"] for p in cat["presets"] if p.get("model_id") == preset["model_id"]]
        for cp in engine_presets.list_custom_presets(self.root, model_id=preset["model_id"]):
            avail_ids.append(cp["preset_id"])
        new_spec["preset_meta"] = {
            "preset_id": preset["preset_id"],
            "active_preset_id": preset["preset_id"],
            "last_verified_preset_id": prev_verified,
            "preset_fingerprint": fp,
            "scenario": preset["scenario"],
            "available_presets": avail_ids,
            "catalog_schema_version": 1,
            "engine_version": plan.get("engine_version") or "0.2.27",
        }

        engines_map[engine_id] = new_spec
        engine_presets._validate_next_engines(self.root, engines_map)
        engine_presets.write_tuning_conf_atomic(tuning_path, plan["tuning_ini"])
        new_rev = config.write_engines(self.root, engines_map, cur_rev)
        return new_rev, new_spec, engines_map, old_spec, old_conf_bytes

    def _mark_verified_preset(self, engine_id: str, preset_id: str,
                              preset_fingerprint: str | None = None) -> None:
        """写入独立 0600 sidecar 账本 <root>/presets/verified.json。

        严禁在 mgr.start() 之后回写 engines.json：P1 launch_txn / managed_reclaim
        以 launch_txn.canonical_fingerprint(spec) 强绑定在跑容器声明指纹，启后改动
        engines.json 会导致后续 stop/switch 触发 409 pending_reclaim。"""
        with self._lock:
            ledger = read_verified_presets(self.root)
            ledger[engine_id] = {
                "last_verified_preset_id": preset_id,
                "preset_fingerprint": preset_fingerprint,
                "verified_at": _now_iso(),
            }
            _write_json_0600_atomic(_verified_ledger_path(self.root), ledger)

    def _restore_engine_backup(self, engine_id: str, old_spec: dict[str, Any],
                               old_conf_bytes: bytes | None) -> None:
        tuning_path = engine_presets.managed_tuning_conf_path(self.root, engine_id)
        if old_conf_bytes is not None:
            engine_presets.write_tuning_conf_atomic(tuning_path, old_conf_bytes.decode("utf-8", errors="replace"))
        for _ in range(3):
            view = config.read_engines(self.root)
            engines_map = copy.deepcopy(view["engines"])
            engines_map[engine_id] = copy.deepcopy(old_spec)
            try:
                config.write_engines(self.root, engines_map, view["revision"])
                return
            except config.RevisionConflict:
                continue

    def start_scene(self, payload: dict[str, Any], *,
                    catalog: dict[str, Any] | None = None,
                    host_hw: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        """POST /admin/engines/scenes/start：场景一键启动（幂等 already_running / 他引擎占卡 409）。"""
        if not isinstance(payload, dict):
            raise engine_presets.PresetError("invalid_preset_schema", "请求体必须为 JSON 对象", http=400)
        request_id = payload.get("request_id")
        if request_id is not None and (not isinstance(request_id, str) or not request_id.strip()):
            raise engine_presets.PresetError("invalid_preset_schema", "request_id 须为非空字符串", http=400)
        digest = hashlib.sha256(json.dumps(
            {"action": "start", **{k: v for k, v in payload.items() if k not in ("wait", "timeout_s")}},
            sort_keys=True, ensure_ascii=False,
        ).encode("utf-8")).hexdigest()
        reused = self._check_idempotency(request_id, digest)
        if reused is not None:
            return (200 if reused.get("stage") == "committed" else 202), reused

        eid, spec, preset, _, cat = resolve_scene_target(
            self.root,
            scene_id=payload.get("scene_id"),
            preset_id=payload.get("preset_id"),
            engine_id=payload.get("engine_id"),
            catalog=catalog,
        )
        plan = engine_presets.plan_preset(
            preset["preset_id"], catalog=cat, root=self.root,
            host_ram_gib=payload.get("host_ram_gib"),
            gpu_vram_gib=payload.get("gpu_vram_gib"),
            disk_kv_gib=payload.get("disk_kv_gib"),
            host_hw=host_hw,
        )
        if plan["blocking_errors"]:
            first = plan["blocking_errors"][0]
            raise engine_presets.PresetError(
                first["code"], first["message"],
                http=int(first.get("http", 422)), exit_code=2,
                extra={"blocking_errors": plan["blocking_errors"], "plan": plan},
            )

        target_fp = engine_presets.preset_fingerprint(plan["tuning_ini"])
        gk = _gpu_key_of(spec)
        engines_map = config.read_engines(self.root)["engines"]

        # 若目标已以相同 fingerprint 在跑 → 幂等 200 already_running
        kind, _ = self._classify_safe(eid, spec)
        if kind == "owned":
            labels = self._inspect_labels_safe(eid)
            cur_pm = spec.get("preset_meta") if isinstance(spec.get("preset_meta"), dict) else {}
            live_fp = labels.get("preset_fingerprint") or cur_pm.get("preset_fingerprint")
            live_pid = labels.get("preset_id") or cur_pm.get("active_preset_id") or cur_pm.get("preset_id")
            if live_fp == target_fp or (live_fp is None and live_pid == preset["preset_id"]):
                return 200, {
                    "ok": True,
                    "status": "already_running",
                    "engine_id": eid,
                    "preset_id": preset["preset_id"],
                    "scene_id": _scene_id_of(eid, preset["preset_id"]),
                    "gpu_key": gk,
                }
            # 同引擎正在跑旧模式 → 缺省走 switch 逻辑（需 allow_preempt_managed 或提示用 switch）
            if not payload.get("allow_preempt_managed"):
                raise engine_presets.PresetError(
                    "gpu_occupied_by_engine",
                    f"引擎 {eid} 正在以其他模式（{live_pid or 'unknown'}）运行，请使用 scene switch 一键切换",
                    http=409,
                    exit_code=4,
                    extra={"holder_engine_id": eid, "holder_scene_id": _scene_id_of(eid, live_pid)},
                )

        holders = self._find_gpu_holders(engines_map, gk, exclude=eid)
        if holders and not payload.get("allow_preempt_managed"):
            h_eid = holders[0]
            h_sp = engines_map[h_eid]
            h_pm = h_sp.get("preset_meta") if isinstance(h_sp.get("preset_meta"), dict) else {}
            h_pid = h_pm.get("active_preset_id") or h_pm.get("preset_id")
            raise engine_presets.PresetError(
                "gpu_occupied_by_engine",
                f"GPU {gk} 已被受管引擎 {h_eid} 占用，请使用 scene switch 显式切换",
                http=409,
                exit_code=4,
                extra={"holder_engine_id": h_eid, "holder_scene_id": _scene_id_of(h_eid, h_pid)},
            )

        # 若需抢占或走正常启动，统一复用 switch 编排器执行异步事务
        switch_payload = {
            "target_scene_id": _scene_id_of(eid, preset["preset_id"]),
            "target_engine_id": eid,
            "target_preset_id": preset["preset_id"],
            "auto_rollback": bool(payload.get("auto_rollback", True)),
            "expected_revision": payload.get("expected_revision"),
            "request_id": request_id,
            "wait": bool(payload.get("wait", False)),
            "timeout_s": payload.get("timeout_s", 120),
            "host_ram_gib": payload.get("host_ram_gib"),
            "gpu_vram_gib": payload.get("gpu_vram_gib"),
            "disk_kv_gib": payload.get("disk_kv_gib"),
            "_action_override": "start",
            "_digest_override": digest,
        }
        return self.switch_scene(switch_payload, catalog=cat, host_hw=host_hw)

    def stop_scene(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """POST /admin/engines/scenes/stop：场景一键优雅停止（保留 64 GiB /cache 与 0600 tuning.conf）。"""
        if not isinstance(payload, dict):
            raise engine_presets.PresetError("invalid_preset_schema", "请求体必须为 JSON 对象", http=400)
        request_id = payload.get("request_id")
        if request_id is not None and (not isinstance(request_id, str) or not request_id.strip()):
            raise engine_presets.PresetError("invalid_preset_schema", "request_id 须为非空字符串", http=400)
        digest = hashlib.sha256(json.dumps(
            {"action": "stop", **{k: v for k, v in payload.items() if k not in ("wait", "timeout_s")}},
            sort_keys=True, ensure_ascii=False,
        ).encode("utf-8")).hexdigest()
        reused = self._check_idempotency(request_id, digest)
        if reused is not None:
            return (200 if reused.get("stage") == "committed" else 202), reused

        engines_map = config.read_engines(self.root)["engines"]
        target_eid = (payload.get("engine_id") or "").strip() or None
        gpu_filter = (payload.get("gpu_uuid") or "").strip() or None
        if target_eid is None:
            if not payload.get("active", True):
                raise engine_presets.PresetError("invalid_preset_schema", "必须提供 engine_id 或 active=true", http=400)
            # 查找当前在跑的 AtlasInfer 受管引擎
            for eid, sp in sorted(engines_map.items()):
                if not isinstance(sp, dict) or sp.get("managed_adapter") != "atlasinfer":
                    continue
                if gpu_filter and _gpu_key_of(sp) != gpu_filter:
                    continue
                kind, _ = self._classify_safe(eid, sp)
                if kind == "owned":
                    target_eid = eid
                    break
            if target_eid is None:
                return 200, {"ok": True, "status": "already_stopped", "stopped": []}
        else:
            if target_eid not in engines_map:
                raise engine_presets.PresetError("no_such_engine", f"未找到引擎：{target_eid}", http=404, exit_code=1)

        spec = engines_map[target_eid]
        kind, _ = self._classify_safe(target_eid, spec)
        if kind != "owned":
            return 200, {"ok": True, "status": "already_stopped", "engine_id": target_eid, "stopped": []}

        gk = _gpu_key_of(spec)
        pm = spec.get("preset_meta") if isinstance(spec.get("preset_meta"), dict) else {}
        src_pid = pm.get("active_preset_id") or pm.get("preset_id")
        jid = secrets.token_hex(8)
        job: dict[str, Any] = {
            "job_id": jid,
            "action": "stop",
            "transition_kind": "stop",
            "gpu_key": gk,
            "source_engine_id": target_eid,
            "source_preset_id": src_pid,
            "source_scene_id": _scene_id_of(target_eid, src_pid),
            "target_engine_id": None,
            "target_preset_id": None,
            "target_scene_id": None,
            "stage": "preflight",
            "stages_history": [],
            "auto_rollback": False,
            "cache_preserved": True,
            "request_id": request_id,
            "error": None,
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
            "finished_at": None,
        }
        ev = self._acquire_gpu_job(gk, job, request_id, digest)

        def _worker() -> None:
            try:
                self._set_stage(job, "draining_source", detail=f"优雅停机 {target_eid}")
                if self.mgr is not None:
                    self.mgr.stop(target_eid, spec)
                self._set_stage(job, "releasing_lease", detail="核实容器退出与 GPU 租约释放")
                k_after, _ = self._classify_safe(target_eid, spec)
                if k_after == "owned":
                    job["error"] = {"code": "pending_reclaim", "http": 409,
                                    "message": f"引擎 {target_eid} 停机后仍检测到存活，拒绝声明释放"}
                    self._set_stage(job, "failed", detail="pending_reclaim")
                    return
                self._set_stage(job, "committed", detail=f"已释放 {target_eid} 显存，/cache 完整保留")
            except Exception as exc:  # noqa: BLE001
                code = getattr(exc, "code", None) or "stop_failed"
                http_c = getattr(exc, "http", 500)
                if "reclaim" in str(code).lower():
                    code, http_c = "pending_reclaim", 409
                job["error"] = {"code": code, "http": http_c,
                                "message": getattr(exc, "detail", None) or str(exc)}
                self._set_stage(job, "failed", detail=str(code))
            finally:
                self._release_gpu_job(gk, jid)

        threading.Thread(target=_worker, name=f"scene-stop-{jid}", daemon=True).start()
        return self._wait_if_requested(
            jid, ev,
            wait=bool(payload.get("wait", False)),
            timeout_s=float(payload.get("timeout_s", 90)),
        )

    def switch_scene(self, payload: dict[str, Any], *,
                     catalog: dict[str, Any] | None = None,
                     host_hw: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        """POST /admin/engines/scenes/switch：同模型切模式 & 跨模型独占热切换 + 自动回滚。"""
        if not isinstance(payload, dict):
            raise engine_presets.PresetError("invalid_preset_schema", "请求体必须为 JSON 对象", http=400)
        action = str(payload.get("_action_override") or "switch")
        request_id = payload.get("request_id")
        if request_id is not None and (not isinstance(request_id, str) or not request_id.strip()):
            raise engine_presets.PresetError("invalid_preset_schema", "request_id 须为非空字符串", http=400)
        digest = payload.get("_digest_override") or hashlib.sha256(json.dumps(
            {"action": action, **{k: v for k, v in payload.items()
                                  if k not in ("wait", "timeout_s", "_action_override", "_digest_override")}},
            sort_keys=True, ensure_ascii=False,
        ).encode("utf-8")).hexdigest()
        reused = self._check_idempotency(request_id, digest)
        if reused is not None:
            return (200 if reused.get("stage") == "committed" else 202), reused

        target_eid, target_spec, preset, _, cat = resolve_scene_target(
            self.root,
            scene_id=payload.get("target_scene_id") or payload.get("scene_id"),
            preset_id=payload.get("target_preset_id") or payload.get("preset_id"),
            engine_id=payload.get("target_engine_id") or payload.get("engine_id"),
            catalog=catalog,
        )
        expected_rev = payload.get("expected_revision")
        if expected_rev is not None:
            if isinstance(expected_rev, bool) or not isinstance(expected_rev, int):
                raise engine_presets.PresetError("invalid_preset_schema", "expected_revision 必须为整数", http=400)
            cur_rev = config.read_engines(self.root)["revision"]
            if expected_rev != cur_rev:
                raise engine_presets.PresetError(
                    "revision_conflict",
                    f"engines.json 版本已漂移（期望 {expected_rev}，当前 {cur_rev}）",
                    http=409,
                    exit_code=4,
                    extra={"current_revision": cur_rev},
                )

        plan = engine_presets.plan_preset(
            preset["preset_id"], catalog=cat, root=self.root,
            host_ram_gib=payload.get("host_ram_gib"),
            gpu_vram_gib=payload.get("gpu_vram_gib"),
            disk_kv_gib=payload.get("disk_kv_gib"),
            host_hw=host_hw,
        )
        if plan["blocking_errors"]:
            first = plan["blocking_errors"][0]
            raise engine_presets.PresetError(
                first["code"], first["message"],
                http=int(first.get("http", 422)), exit_code=2,
                extra={"blocking_errors": plan["blocking_errors"], "plan": plan},
            )

        gk = _gpu_key_of(target_spec)
        engines_map = config.read_engines(self.root)["engines"]
        target_kind, _ = self._classify_safe(target_eid, target_spec)
        other_holders = self._find_gpu_holders(engines_map, gk, exclude=target_eid)

        source_eid: str | None = None
        source_spec: dict[str, Any] | None = None
        if target_kind == "owned":
            source_eid = target_eid
            source_spec = copy.deepcopy(target_spec)
            transition_kind = "same_model_mode"
        elif other_holders:
            source_eid = other_holders[0]
            source_spec = copy.deepcopy(engines_map[source_eid])
            transition_kind = "cross_model_exclusive"
        else:
            transition_kind = "cold_start"

        src_pm = (source_spec or {}).get("preset_meta") if isinstance((source_spec or {}).get("preset_meta"), dict) else {}
        src_pid = src_pm.get("active_preset_id") or src_pm.get("preset_id")
        auto_rollback = bool(payload.get("auto_rollback", True))

        jid = secrets.token_hex(8)
        job: dict[str, Any] = {
            "job_id": jid,
            "action": action,
            "transition_kind": transition_kind,
            "gpu_key": gk,
            "source_engine_id": source_eid,
            "source_preset_id": src_pid,
            "source_scene_id": _scene_id_of(source_eid, src_pid) if source_eid else None,
            "target_engine_id": target_eid,
            "target_preset_id": preset["preset_id"],
            "target_scene_id": _scene_id_of(target_eid, preset["preset_id"]),
            "stage": "preflight",
            "stages_history": [],
            "auto_rollback": auto_rollback,
            "cache_preserved": True,
            "request_id": request_id,
            "error": None,
            "rollback_detail": None,
            "revision": None,
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
            "finished_at": None,
        }
        ev = self._acquire_gpu_job(gk, job, request_id, digest)

        def _worker() -> None:
            old_target_spec: dict[str, Any] | None = None
            old_target_conf: bytes | None = None
            applied = False
            stopped_source = False
            try:
                self._set_stage(job, "preflight", detail=f"{transition_kind}: {job['target_scene_id']}")

                # 1) 若存在运行中源容器 → 排空停机 + 核实释租
                if source_eid is not None and source_spec is not None:
                    self._set_stage(job, "draining_source", detail=f"排空并停机源引擎 {source_eid}")
                    if self.mgr is not None:
                        self.mgr.stop(source_eid, source_spec)
                    self._set_stage(job, "releasing_lease", detail=f"核实 {source_eid} 退场与 GPU 租约释放")
                    k_chk, _ = self._classify_safe(source_eid, source_spec)
                    if k_chk == "owned":
                        job["error"] = {"code": "pending_reclaim", "http": 409,
                                        "message": f"源引擎 {source_eid} 未证实释租，拒绝强启目标"}
                        self._set_stage(job, "failed", detail="pending_reclaim")
                        return
                    stopped_source = True

                # 2) 应用目标典配：原子写 0600 tuning.conf + CAS engines.json
                self._set_stage(job, "applying_preset", detail=f"写入 0600 tuning.conf ({preset['preset_id']})")
                new_rev, new_spec, _, old_target_spec, old_target_conf = self._apply_preset_to_engine(
                    target_eid, preset, plan, cat, expected_revision=expected_rev
                )
                job["revision"] = new_rev
                applied = True

                # 3) 启动目标容器
                self._set_stage(job, "starting_target", detail=f"启动目标引擎 {target_eid}")
                start_out: dict[str, Any] = {}
                if self.mgr is not None:
                    start_out = self.mgr.start(target_eid, new_spec) or {}

                # 4) 核验就绪（/readyz + /v1/models 已由 mgr.start 强制门控；补 P4 只读诊断采样）
                self._set_stage(job, "verifying_ready", detail="核验就绪、服务模型与 P4 运行态")
                if isinstance(new_spec.get("admin_port"), int):
                    try:
                        rsi = rsi_diagnostics.collect_rsi_diagnostics(target_eid, new_spec, mgr=self.mgr)
                        job["rsi_summary"] = {
                            "collection_state": rsi.get("collection_state"),
                            "runtime_state": rsi.get("runtime_state"),
                            "served_model": rsi.get("served_model"),
                            "engine_version": rsi.get("engine_version"),
                        }
                    except Exception:  # noqa: BLE001 — P4 只读观测降级不阻断已就绪数据面
                        pass
                self._mark_verified_preset(
                    target_eid,
                    preset["preset_id"],
                    preset_fingerprint=(new_spec.get("preset_meta") or {}).get("preset_fingerprint"),
                )
                job["lifecycle"] = start_out
                self._set_stage(job, "committed", detail=f"已就绪 {job['target_scene_id']}")

            except Exception as exc:  # noqa: BLE001
                orig_err = {
                    "code": getattr(exc, "code", None) or "scene_switch_failed",
                    "http": getattr(exc, "http", 500),
                    "message": getattr(exc, "detail", None) or str(exc),
                }
                job["error"] = orig_err

                if auto_rollback and (applied or stopped_source):
                    self._set_stage(job, "rolling_back", detail=f"启动/核验失败，自动回滚：{orig_err['message']}")
                    try:
                        # 确保失败半态目标容器已停净
                        if self.mgr is not None and applied:
                            try:
                                cur_t = config.read_engines(self.root)["engines"].get(target_eid)
                                if isinstance(cur_t, dict):
                                    self.mgr.stop(target_eid, cur_t)
                            except Exception:  # noqa: BLE001
                                pass
                        # 还原目标 tuning.conf 与 engines.json 备份
                        if applied and old_target_spec is not None:
                            self._restore_engine_backup(target_eid, old_target_spec, old_target_conf)
                        # 若源引擎原在运行 → 拉回原源引擎/原模式
                        if stopped_source and source_eid is not None and source_spec is not None and self.mgr is not None:
                            restored_spec = config.read_engines(self.root)["engines"].get(source_eid) or source_spec
                            rb_out = self.mgr.start(source_eid, restored_spec)
                            job["rollback_detail"] = {"restored_engine_id": source_eid, "lifecycle": rb_out}
                        else:
                            job["rollback_detail"] = {"restored_config_only": True}
                        self._set_stage(job, "rolled_back", detail="已回滚恢复原场景")
                    except Exception as rb_exc:  # noqa: BLE001
                        job["rollback_detail"] = {
                            "error": getattr(rb_exc, "detail", None) or str(rb_exc),
                        }
                        self._set_stage(job, "rollback_failed", detail="回滚亦失败，需人工复核")
                else:
                    self._set_stage(job, "failed", detail=orig_err["code"])
            finally:
                self._release_gpu_job(gk, jid)

        threading.Thread(target=_worker, name=f"scene-switch-{jid}", daemon=True).start()
        return self._wait_if_requested(
            jid, ev,
            wait=bool(payload.get("wait", False)),
            timeout_s=float(payload.get("timeout_s", 150)),
        )


# ---------- CLI 子命令入口（atlasfabric scene <list|status|start|stop|switch|job>） ----------

def _loopback_req(port: int, method: str, path: str, body: dict[str, Any] | None = None,
                  *, timeout: float = 180.0) -> tuple[int, dict[str, Any]]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Host": f"127.0.0.1:{port}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method, headers=headers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return int(exc.code), json.loads(raw)
        except ValueError:
            return int(exc.code), {"error": f"http_{exc.code}", "message": raw}
    except OSError as exc:
        return 0, {"error": "gateway_unreachable", "message": str(exc)}


def _poll_job_cli(port: int, job_id: str, *, timeout_s: float, as_json: bool) -> tuple[int, dict[str, Any]]:
    deadline = time.monotonic() + max(1.0, float(timeout_s))
    last_stage = None
    last_snap: dict[str, Any] = {"job_id": job_id, "stage": "preflight"}
    while time.monotonic() < deadline:
        code, snap = _loopback_req(port, "GET", f"/admin/engines/scenes/jobs/{job_id}", timeout=10.0)
        if code == 200 and isinstance(snap, dict):
            last_snap = snap
            st = snap.get("stage")
            if st != last_stage:
                last_stage = st
                print(f"[scene job {job_id}] stage={st}", file=sys.stderr, flush=True)
            if st in TERMINAL_STAGES:
                if st == "committed":
                    return 0, snap
                if st == "rollback_failed":
                    return 3, snap
                return 1, snap
        time.sleep(1.0)
    return 3, {**last_snap, "wait_timed_out": True}


def cmd_scene(argv: list[str], root: Path) -> int:
    """`atlasfabric scene <list|status|start|stop|switch|job>` CLI 分派。"""
    parser = argparse.ArgumentParser(
        prog="atlasfabric scene",
        description="AtlasInfer 场景（模型 × 模式预设）一键启停、原子切换与任务查询",
    )
    parser.add_argument("--port", type=int, default=None, help="本机网关端口（缺省自动探测）")
    sub = parser.add_subparsers(dest="sub", required=True)

    p_list = sub.add_parser("list", help="列出所有已注册引擎的可执行场景与当前运行/漂移状态")
    p_list.add_argument("--model", default=None)
    p_list.add_argument("--json", action="store_true", dest="as_json")

    p_st = sub.add_parser("status", help="查看每张 GPU 活跃场景、漂移标记与在途任务")
    p_st.add_argument("--gpu", default=None)
    p_st.add_argument("--json", action="store_true", dest="as_json")

    p_start = sub.add_parser("start", help="一键启动场景")
    p_start.add_argument("target")
    p_start.add_argument("--wait", dest="wait", action="store_true", default=True)
    p_start.add_argument("--no-wait", dest="wait", action="store_false")
    p_start.add_argument("--timeout", type=int, default=120)
    p_start.add_argument("--json", action="store_true", dest="as_json")

    p_stop = sub.add_parser("stop", help="一键优雅停止场景（释放显存，保留持久化 SSD /cache）")
    p_stop.add_argument("engine_id", nargs="?", default=None)
    p_stop.add_argument("--active", action="store_true")
    p_stop.add_argument("--gpu", default=None)
    p_stop.add_argument("--timeout", type=int, default=90)
    p_stop.add_argument("--json", action="store_true", dest="as_json")

    p_sw = sub.add_parser("switch", help="一键原子切换场景（同模型切模式 / 跨模型独占热切换）")
    p_sw.add_argument("target")
    p_sw.add_argument("--no-rollback", action="store_true")
    p_sw.add_argument("--wait", dest="wait", action="store_true", default=True)
    p_sw.add_argument("--no-wait", dest="wait", action="store_false")
    p_sw.add_argument("--timeout", type=int, default=150)
    p_sw.add_argument("--json", action="store_true", dest="as_json")

    p_job = sub.add_parser("job", help="查询单次启停/切换任务状态（支持离线读取 scene-jobs/）")
    p_job.add_argument("job_id", nargs="?", default=None)
    p_job.add_argument("--latest", action="store_true")
    p_job.add_argument("--json", action="store_true", dest="as_json")

    try:
        a = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    gw_port = a.port or connect.read_running_port(root)

    if a.sub == "job":
        if a.latest:
            jobs = list_scene_jobs(root, limit=1)
            if not jobs:
                print(json.dumps({"error": "no_scene_jobs", "message": "尚无场景切换任务记录"}, ensure_ascii=False),
                      file=sys.stderr, flush=True)
                return 1
            snap = jobs[0]
        elif a.job_id:
            if gw_port is not None:
                code, snap = _loopback_req(gw_port, "GET", f"/admin/engines/scenes/jobs/{a.job_id}", timeout=10.0)
                if code != 200:
                    snap = read_scene_job(root, a.job_id) or snap
                    if "stage" not in snap:
                        print(json.dumps(snap, ensure_ascii=False), file=sys.stderr, flush=True)
                        return 2
            else:
                snap = read_scene_job(root, a.job_id)
                if snap is None:
                    print(json.dumps({"error": "unknown_scene_job", "job_id": a.job_id}, ensure_ascii=False),
                          file=sys.stderr, flush=True)
                    return 2
        else:
            print("用法：atlasfabric scene job <job_id | --latest>", file=sys.stderr, flush=True)
            return 2
        print(json.dumps(snap, ensure_ascii=False, indent=2), flush=True)
        return 0 if snap.get("stage") in ("committed", None) or snap.get("stage") not in TERMINAL_STAGES else 1

    if a.sub in ("list", "status"):
        if gw_port is not None:
            qs = f"?gpu={a.gpu}" if (a.sub == "status" and getattr(a, "gpu", None)) else ""
            code, data = _loopback_req(gw_port, "GET", f"/admin/engines/scenes/status{qs}", timeout=15.0)
            if code != 200:
                data = SceneManager(root, None).scenes_status(gpu_uuid=getattr(a, "gpu", None))
        else:
            data = SceneManager(root, None).scenes_status(gpu_uuid=getattr(a, "gpu", None))
        if a.sub == "list" and a.model:
            data["engines"] = [e for e in data.get("engines", []) if e.get("model_id") == a.model]
        if a.as_json:
            print(json.dumps(data, ensure_ascii=False, indent=2), flush=True)
        elif a.sub == "list":
            for eng in data.get("engines", []):
                eid = eng["engine_id"]
                for p in eng.get("available_presets", []):
                    is_run = eng.get("ownership") == "owned" and (
                        eng.get("running_preset_id") == p["preset_id"]
                        or (not eng.get("running_preset_id") and eng.get("declared_preset_id") == p["preset_id"])
                    )
                    is_drift = is_run and eng.get("drift")
                    mark = "[!]" if is_drift else ("[*]" if is_run else "   ")
                    print(
                        f"{mark} {p['scene_id']}  ctx={p.get('max_context')} bs={p.get('max_concurrency')} "
                        f"vram~{p.get('estimated_vram_mib')}MiB ram_hot={p.get('recommended_host_cache_mib')}MiB "
                        f"ssd={p.get('recommended_disk_kv_gib')}GiB",
                        flush=True,
                    )
        else:
            act = data.get("active_scene")
            if act:
                print(f"ACTIVE: {act['scene_id']} (gpu={act['gpu_key']} health={act.get('health')} drift={act.get('drift')})", flush=True)
            else:
                print("ACTIVE: idle（当前无运行场景）", flush=True)
            for eng in data.get("engines", []):
                print(
                    f"  {eng['engine_id']}: ownership={eng['ownership']} "
                    f"declared={eng.get('declared_preset_id')} running={eng.get('running_preset_id')} drift={eng.get('drift')}",
                    flush=True,
                )
        return 0

    if gw_port is None:
        print(json.dumps({"error": "gateway_not_running", "message": "未检测到运行中的本机网关，请先 atlasfabric start"},
                         ensure_ascii=False), file=sys.stderr, flush=True)
        return 1

    if a.sub == "start":
        code, res = _loopback_req(
            gw_port, "POST", "/admin/engines/scenes/start",
            {"scene_id": a.target, "wait": False, "timeout_s": a.timeout},
            timeout=30.0,
        )
        if code == 200:
            print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
            return 0
        if code == 202 and a.wait and isinstance(res.get("job_id"), str):
            rc, snap = _poll_job_cli(gw_port, res["job_id"], timeout_s=a.timeout, as_json=a.as_json)
            print(json.dumps(snap, ensure_ascii=False, indent=2), flush=True)
            return rc
        if code == 202:
            print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
            return 0
        print(json.dumps(res, ensure_ascii=False), file=sys.stderr, flush=True)
        return 4 if code == 409 else (2 if code in (400, 404, 422) else 1)

    if a.sub == "stop":
        body: dict[str, Any] = {"wait": False, "timeout_s": a.timeout}
        if a.engine_id:
            body["engine_id"] = a.engine_id
        else:
            body["active"] = True
        if a.gpu:
            body["gpu_uuid"] = a.gpu
        code, res = _loopback_req(gw_port, "POST", "/admin/engines/scenes/stop", body, timeout=30.0)
        if code == 200:
            print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
            return 0
        if code == 202 and isinstance(res.get("job_id"), str):
            rc, snap = _poll_job_cli(gw_port, res["job_id"], timeout_s=a.timeout, as_json=a.as_json)
            print(json.dumps(snap, ensure_ascii=False, indent=2), flush=True)
            return rc
        print(json.dumps(res, ensure_ascii=False), file=sys.stderr, flush=True)
        return 4 if code == 409 else (2 if code in (400, 404, 422) else 1)

    if a.sub == "switch":
        code, res = _loopback_req(
            gw_port, "POST", "/admin/engines/scenes/switch",
            {
                "target_scene_id": a.target,
                "auto_rollback": not a.no_rollback,
                "wait": False,
                "timeout_s": a.timeout,
            },
            timeout=30.0,
        )
        if code == 202 and a.wait and isinstance(res.get("job_id"), str):
            rc, snap = _poll_job_cli(gw_port, res["job_id"], timeout_s=a.timeout, as_json=a.as_json)
            print(json.dumps(snap, ensure_ascii=False, indent=2), flush=True)
            return rc
        if code in (200, 202):
            print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
            return 0
        print(json.dumps(res, ensure_ascii=False), file=sys.stderr, flush=True)
        return 4 if code == 409 else (2 if code in (400, 404, 422) else 1)

    return 2
