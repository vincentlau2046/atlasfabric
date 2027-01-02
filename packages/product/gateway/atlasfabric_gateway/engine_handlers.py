"""engine_handlers — 引擎/能力包域 Handler 方法（Q12 T1 第 3 步，0.1.47 工单 39cc）。

从 server.py 逐字搬移（parity-only）：EngineHandlersMixin 十方法 +
模块级 _packs_status_record/_packs_fail/_packs_install_worker/_validate_engines
+ 引擎域助手（_VALID_GPU_ROLES/_is_protected_env_key/_free_tcp_port/
_disk_free_mb/_host_platform_key/_valid_health_request_target）——
经 `self.deps.*` 访问 make_server 闭包局部态（ServerDeps 纯前缀注入，
同既有四 mixin 先例）。

依赖纪律：本模块禁反向 import server（server → 本模块单向）。
"""
from __future__ import annotations

import json
import shutil
import socket  # _free_tcp_port 随迁引用
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import cloud as cloud_mod
from . import config
from . import deploy_wizard as deploy_wizard_mod
from . import device_contract
from . import engine_presets as engine_presets_mod
from . import engines as engine_mod
from . import packs as packs_mod
from . import readiness
from .config import _fabric_namespace_conflicts
from .pools_http import _affected_pools_for_models


class EngineHandlersMixin:
    """引擎/能力包域 Handler 方法（逐字搬移+deps 注入前缀改写）。"""

    # 原 Handler 类属性（make_server 1651 行闭包内类体赋值）——Mixin 类属性
    # 同名继承，self._ENGINE_ACTIONS 语义不变。
    _ENGINE_ACTIONS = ("start", "stop", "restart", "sleep", "wake", "adopt")  # Q04 D1 增 restart

    def _handle_packs_status(self) -> None:
        state = packs_mod.read_state(self.deps.root)["packs"]
        self._json(200, {"packs": [_packs_status_record(pid, rec, self.deps.root)
                                   for pid, rec in state.items()]})

    def _handle_packs_policy(self, body: bytes) -> None:
        payload = self._cloud_parse(body)
        if payload is None:
            self._json(400, {"error": "invalid_json"})
            return
        policy = {"max_model_parameters_b": payload.get("max_model_parameters_b",
                                                         packs_mod.POLICY_DEFAULT["max_model_parameters_b"]),
                  "system_reserved_memory_mb": payload.get("system_reserved_memory_mb",
                                                           packs_mod.POLICY_DEFAULT["system_reserved_memory_mb"])}
        try:
            packs_mod.write_policy(self.deps.root, policy)
        except (TypeError, ValueError):
            self._json(400, {"error": "invalid_config",
                             "issues": [f"策略值须在 [{packs_mod.POLICY_MIN}, {packs_mod.POLICY_MAX}] 内"]})
            return
        self._json(200, packs_mod.read_policy(self.deps.root))

    def _handle_packs_install(self, body: bytes) -> None:
        payload = self._cloud_parse(body)
        if payload is None:
            self._json(400, {"error": "invalid_json"})
            return
        pid = payload.get("pack_id")
        if not isinstance(pid, str) or not pid:
            self._json(400, {"error": "invalid request"})
            return
        if payload.get("gpu_devices"):
            self._json(400, {"error": "invalid request",
                             "message": "本版本不支持设备域（gpu_devices）"})
            return
        entry = next((p for p in packs_mod.load_catalog() if p["pack_id"] == pid), None)
        if entry is None:
            self._json(404, {"error": "unknown_pack_id", "pack_id": pid})
            return
        if packs_mod.active_record(self.deps.root, pid) is not None:
            self._json(409, {"error": "already_installed_or_installing", "pack_id": pid})
            return
        # 终审 C2：包桥只许占用自己写入的引擎声明——engines.json 已有同名
        # 声明（用户手工引擎/另一包）时拒绝，绝不静默覆盖
        if pid in config.read_engines(self.deps.root)["engines"]:
            self._json(409, {"error": "engine_id_occupied", "pack_id": pid,
                             "message": "engines.json 已有同名引擎声明，"
                                        "包不得占用（请改名或先移除该声明）"})
            return
        # 块9 O3 S5（F-4 条目层 + R-O3-2）：override 形态校验 → 条目层平台
        # 门禁 → 占位条目 override 通道——先于资源 admit（条目资格优先）
        override = payload.get("image_override")
        if override is not None and \
                (not isinstance(override, str) or not override):
            self._json(400, {"error": "invalid_request", "pack_id": pid,
                             "message": "image_override 必须是非空字符串"})
            return
        # S7 并办 (b)：进程形态条目（runtime 非 docker）无镜像可覆盖——
        # 一律 400 不受理（原实现被静默接受，覆盖语义在进程形态上无意义）
        if override is not None and \
                ((entry.get("manifest") or {}).get("runtime") or {}).get(
                    "engine") != "docker":
            self._json(400, {"error": "image_override_unsupported",
                             "pack_id": pid,
                             "message": "进程形态条目（runtime 非 docker）"
                                        "无镜像可覆盖——image_override "
                                        "不受理"})
            return
        host_key = _host_platform_key()
        entry_platforms = entry.get("platforms")
        if entry_platforms and host_key not in entry_platforms:
            self._json(409, {"error": "platform_unsupported", "pack_id": pid,
                             "message": f"本机平台 {host_key} 不在条目声明平台 "
                                        f"{sorted(entry_platforms)} 内，拒绝安装"})
            return
        if entry.get("synthetic_placeholder") and not override:
            self._json(400, {"error": "catalog_placeholder_requires_override",
                             "pack_id": pid,
                             "message": "占位条目（synthetic_placeholder）须在安装"
                                        "请求提供 image_override（真镜像不落公开"
                                        " catalog，R-O3-2）"})
            return
        manifest = entry["manifest"]
        # A-B9/A-B10 准入：拒绝与降级均发诊断事件（fail-visible）；
        # platform/total_memory 传真实本机探测事实（D4-4：形参收下不用 →
        # 参与判定）；内存门 fail-closed（评审 R-T9-4）——峰值/物理内存
        # 缺事实 resource_unknown 拒绝；platforms 未声明降级放行 + 告警
        # （B5-14 处置，基线差异在案）
        verdict = packs_mod.admit(manifest, packs_mod.read_policy(self.deps.root),
                                  _disk_free_mb(self.deps.root),
                                  platform=packs_mod.detect_platform(),
                                  total_memory_mb=packs_mod.detect_total_memory_mb())
        for warning in verdict["warnings"]:
            self._emit("config", "warning", None, None,
                       f"能力包 {pid} 降级放行：{warning['message']}",
                       warning["reason"], detail=f"dimension={warning['dimension']}")
        if not verdict["allowed"]:
            d = verdict["decision"]
            if d["dimension"] == "platform":
                # platform∉声明 → 409 platform_mismatch；本机事实不足且有
                # 声明 → 409 platform_unverified（IF 判定语义同构）
                code, err = 409, d["reason"]
            else:
                code, err = 422, "admission_rejected"
            self._emit("config", "warning", None, code,
                       f"能力包 {pid} 拒绝安装：{d['message']}",
                       d["reason"], detail=f"dimension={d['dimension']}")
            self._json(code, {"error": err, "pack_id": pid,
                              "message": d.get("message", "准入拒绝"),
                              "decision": d})
            return
        # 块9 O3 S6（B5-17）：原地模型引用——宿主权重路径在场性 fail-closed
        #（缺失带 cause；权重不随包不复制，路径仅供只读挂载消费）
        model_path = (manifest.get("model") or {}).get("path")
        if isinstance(model_path, str) and model_path \
                and not os.path.isdir(model_path):
            self._json(422, {"error": "model_path_missing", "pack_id": pid,
                             "message": f"manifest 引用的宿主模型路径不存在: "
                                        f"{model_path}（原地引用不复制权重，"
                                        f"路径须先在场）"})
            return
        # 0.1.72 P2：受管正式条目（llama_cpp_metal / atlasinfer）预置资产与参数校验
        runtime_cfg = manifest.get("runtime") or {}
        adapter = runtime_cfg.get("adapter")
        install_opts: dict = {}
        if adapter == "llama_cpp_metal":
            bin_path = payload.get("binary_path")
            bin_sha = payload.get("binary_sha256")
            mdl_path = payload.get("model_path")
            mdl_sha = payload.get("model_sha256")
            for k, v in (("binary_path", bin_path), ("binary_sha256", bin_sha),
                         ("model_path", mdl_path), ("model_sha256", mdl_sha)):
                if not isinstance(v, str) or not v.strip():
                    self._json(422, {"error": "missing_prestaged_asset", "pack_id": pid,
                                     "message": f"llama_cpp_metal 安装必须提供 {k}"})
                    return
            bin_chk = readiness.verify_asset_sha256(bin_path, bin_sha, reject_symlink=True)
            if not bin_chk.get("ok"):
                self._json(422, {"error": "asset_verification_failed", "pack_id": pid,
                                 "message": f"二进制资产校验失败：{bin_chk.get('reason')}"})
                return
            mdl_chk = readiness.verify_asset_sha256(mdl_path, mdl_sha, reject_symlink=True)
            if not mdl_chk.get("ok"):
                self._json(422, {"error": "asset_verification_failed", "pack_id": pid,
                                 "message": f"模型资产校验失败：{mdl_chk.get('reason')}"})
                return
            ctx_size = payload.get("ctx_size", 4096)
            if isinstance(ctx_size, bool) or not isinstance(ctx_size, int) or ctx_size < 256:
                self._json(400, {"error": "invalid_request", "pack_id": pid,
                                 "message": "ctx_size 必须为 ≥256 的整数"})
                return
            peak_mb = payload.get("peak_memory_mb",
                                  (manifest.get("resources") or {}).get("peak_memory_mb", 4096))
            if isinstance(peak_mb, bool) or not isinstance(peak_mb, int) or peak_mb <= 0:
                self._json(400, {"error": "invalid_request", "pack_id": pid,
                                 "message": "peak_memory_mb 必须为正整数"})
                return
            alias = payload.get("model_alias") or (manifest.get("model") or {}).get("id")
            if not isinstance(alias, str) or not alias.strip():
                self._json(400, {"error": "invalid_request", "pack_id": pid,
                                 "message": "model_alias 必须为非空字符串"})
                return
            install_opts = {
                "adapter": "llama_cpp_metal",
                "binary_path": bin_chk["realpath"],
                "binary_sha256": bin_chk["sha256"],
                "model_path": mdl_chk["realpath"],
                "model_sha256": mdl_chk["sha256"],
                "model_alias": alias.strip(),
                "ctx_size": ctx_size,
                "peak_memory_bytes": peak_mb * 1024 * 1024,
            }
        elif adapter == "atlasinfer":
            mdl_path = payload.get("model_path")
            mdl_sha = payload.get("model_sha256")
            if not isinstance(mdl_path, str) or not mdl_path.strip():
                self._json(422, {"error": "missing_prestaged_asset", "pack_id": pid,
                                 "message": "atlasinfer 安装必须提供 model_path（宿主 .ninfer 文件绝对路径）"})
                return
            mdl_chk = readiness.verify_asset_sha256(
                mdl_path, mdl_sha if isinstance(mdl_sha, str) and mdl_sha.strip() else None,
                reject_symlink=True)
            if not mdl_chk.get("ok"):
                self._json(422, {"error": "asset_verification_failed", "pack_id": pid,
                                 "message": f"模型资产校验失败：{mdl_chk.get('reason')}"})
                return
            dev_decl = payload.get("device")
            if not isinstance(dev_decl, dict) or not dev_decl:
                self._json(400, {"error": "invalid_request", "pack_id": pid,
                                 "message": "atlasinfer 安装必须声明目标 device（uuid 或 index）"})
                return
            ctx_size = payload.get("ctx_size", 8192)
            if isinstance(ctx_size, bool) or not isinstance(ctx_size, int) or ctx_size < 256:
                self._json(400, {"error": "invalid_request", "pack_id": pid,
                                 "message": "ctx_size 必须为 ≥256 的整数"})
                return
            alias = payload.get("model_alias") or (manifest.get("model") or {}).get("id")
            if not isinstance(alias, str) or not alias.strip():
                self._json(400, {"error": "invalid_request", "pack_id": pid,
                                 "message": "model_alias 必须为非空字符串"})
                return
            install_opts = {
                "adapter": "atlasinfer",
                "model_path": mdl_chk["realpath"],
                "model_sha256": mdl_chk["sha256"],
                "model_alias": alias.strip(),
                "device": dev_decl,
                "ctx_size": ctx_size,
                "admin_port": payload.get("admin_port"),
                "occupancy_policy": payload.get("occupancy_policy"),
            }
        # 0.1.73 P3（K11 别名碰撞登记门禁）：受管条目安装的别名严禁与现有
        # 池名、有效远程上游或已启用云模型裸名碰撞——409 alias_conflict 零写盘。
        if install_opts.get("adapter") in ("llama_cpp_metal", "atlasinfer"):
            conflicts = _managed_alias_conflicts(
                self.deps.root,
                {pid: {"managed_adapter": install_opts["adapter"],
                       "models": [install_opts["model_alias"]]}})
            if conflicts:
                self._json(409, {"error": "alias_conflict", "pack_id": pid,
                                 "conflicts": conflicts,
                                 "message": "受管本地别名与现有池或远程模型冲突"})
                return
        # 记账先于响应：所有权登记（installed_at 先空，worker 完成时补）
        state = packs_mod.read_state(self.deps.root)["packs"]
        state[pid] = {"pack_version": manifest["pack_version"], "status": "installing",
                      "stage": "preflight", "installed_at": None}
        packs_mod.write_state(self.deps.root, state)
        threading.Thread(target=_packs_install_worker,
                         args=(self.deps.root, pid, manifest, override,
                               bool(entry.get("synthetic_placeholder")),
                               install_opts),
                         daemon=True).start()
        self._json(202, {"pack_id": pid, "status": "preflight"})

    def _handle_packs_uninstall(self, body: bytes) -> None:
        payload = self._cloud_parse(body)
        if payload is None:
            self._json(400, {"error": "invalid_json"})
            return
        pid = payload.get("pack_id")
        if not isinstance(pid, str) or not pid:
            self._json(400, {"error": "invalid request"})
            return
        state = packs_mod.read_state(self.deps.root)["packs"]
        rec = state.get(pid)
        if rec is None or rec.get("status") in ("removed", "failed"):
            self._json(404, {"error": "not_installed", "pack_id": pid})
            return
        # 终审 I-A：在途状态不与 worker 争写（装配窗/卸载窗显式拒绝）
        if rec.get("status") == "installing":
            self._json(409, {"error": "install_in_progress", "pack_id": pid,
                             "message": "装配进行中，等待 installed/failed 终态后再卸载"})
            return
        if rec.get("status") == "removing":
            self._json(409, {"error": "uninstall_in_progress", "pack_id": pid})
            return
        if payload.get("confirmed") is not True:
            # E4 安全默认（比 IF「无候选即执行」保守，记账）：未显式确认一律 409
            # 块4 E4 兑现：真实披露将被池引用的引擎模型
            models = ((config.read_engines(self.deps.root)["engines"].get(pid)
                       or {}).get("models")) or []
            self._json(409, {"affected_pools":
                             _affected_pools_for_models(self.deps.root, models)})
            return
        # 终审 C2 所有权核验：只删自己写入的 spec。engines 声明在安装后被
        # 外部改动（或包从未写入该声明）→ 拒卸并保留现场
        engines_view = config.read_engines(self.deps.root)
        es = engines_view["engines"].get(pid)
        # 块4 E4：spec 移除前计算受影响池（终态响应披露）
        affected_pools = _affected_pools_for_models(
            self.deps.root, ((es or {}).get("models")) or [])
        snap = rec.get("engine_spec")
        if es is not None and (snap is None or es != snap):
            self._json(409, {"error": "engine_modified_since_install", "pack_id": pid,
                             "message": "引擎声明在安装后被外部修改，包卸载不会删除它"
                                        "（请先在引擎域处理该声明）"})
            return
        # 卸载序列（E7）：removing → 停引擎（尽力）→ CAS 移除 → removed
        state[pid]["stage"] = "removing"
        state[pid]["status"] = "removing"
        packs_mod.write_state(self.deps.root, state)
        # 8209367197 追加（F4④）：声明缺失（es=None）但对象仍受管——不得
        # 跳过受管回收即 removed；按持久身份走统一回收面（verifier 通过才
        # removed，失败保留可恢复态）
        if self.deps.mgr.is_managed_object(pid):
            try:
                self.deps.mgr.managed_reclaim(
                    pid, es or snap or {},
                    actor="packs-uninstall", action="uninstall")
            except engine_mod.EngineOpError as exc:
                state = packs_mod.read_state(self.deps.root)["packs"]
                if pid in state:
                    state[pid].update({"stage": "removing",
                                       "status": "removing"})
                    packs_mod.write_state(self.deps.root, state)
                self._json(exc.http,
                           {"error": exc.code, "detail": exc.detail,
                            "pack_id": pid})
                return
        elif es is not None:
            try:
                self.deps.mgr.stop(pid, es)  # 不用 _eng_call（其会先发错误响应 → 与 200 双写）
            except engine_mod.EngineOpError as exc:
                # 扫描③（8205808144）：受管回收未完成（pending_reclaim）
                # 不得吞后摘 spec/removed——409 保留声明与可重试状态。
                # 8207054716⑤A：受管对象**任何** stop 失败都不得按 legacy
                # 「已停可移除」吞咽——is_managed 分流：受管失败按原
                # http/code 显式回执，包保持 removing（恢复态），声明保留；
                # 非受管保持 legacy 尽力语义
                if (getattr(exc, "code", None) == "pending_reclaim"
                        or self.deps.mgr.is_managed_object(pid)):
                    state = packs_mod.read_state(self.deps.root)["packs"]
                    if pid in state:
                        state[pid].update({"stage": "removing",
                                           "status": "removing"})
                        packs_mod.write_state(self.deps.root, state)
                    self._json(exc.http,
                               {"error": exc.code, "detail": exc.detail,
                                "pack_id": pid})
                    return
                # 引擎已停/不存在等非回收阻断面=可移除（尽力语义保留）
            except Exception:  # noqa: BLE001 — 已停/不存在均可移除
                if self.deps.mgr.is_managed_object(pid):
                    raise
                pass
        removed = False
        modified_midway = False
        for _ in range(3):
            view = config.read_engines(self.deps.root)
            engines = dict(view["engines"])
            # E7 终审（T7）：所有权核验与 CAS 移除之间声明被并发改动
            # （PUT /admin/engines 只靠文件 CAS、不持管理写锁）→ 报冲突并
            # 保留新声明，不按 ID 无条件 pop 吞掉。核验时无声明（es None）
            # 而窗内被新增同样算改动；声明被删（cur None）则无可删，照常完成。
            cur = engines.get(pid)
            if cur is not None and cur != es:
                modified_midway = True
                break
            engines.pop(pid, None)
            try:
                config.write_engines(self.deps.root, engines, view["revision"])
                removed = True
                break
            except config.RevisionConflict:
                continue
        if modified_midway:
            # 卸载未生效：回滚 installed 可重试；新声明保留（进程已尽力停止）
            state = packs_mod.read_state(self.deps.root)["packs"]
            state[pid].update({"stage": "installed", "status": "installed"})
            packs_mod.write_state(self.deps.root, state)
            self._json(409, {"error": "engine_modified_since_install", "pack_id": pid,
                             "message": "卸载进行中引擎声明被并发修改，包卸载未生效"
                                        "（已回滚到 installed，新声明保留；"
                                        "请先在引擎域处理该声明再卸载）"})
            return
        if not removed:
            # 终审 I-A：CAS 耗尽 ≠ removed——回滚 installed，可重试
            state = packs_mod.read_state(self.deps.root)["packs"]
            state[pid].update({"stage": "installed", "status": "installed"})
            packs_mod.write_state(self.deps.root, state)
            self._json(503, {"error": "remove_failed", "pack_id": pid,
                             "message": "engines.json 持续并发冲突，卸载未生效"
                                        "（已回滚到 installed，可重试）"})
            return
        state = packs_mod.read_state(self.deps.root)["packs"]
        state[pid].update({"stage": "removed", "status": "removed"})
        packs_mod.write_state(self.deps.root, state)
        self._json(200, {"pack_id": pid, "status": "removed",
                         "affected_pools": affected_pools})

    # ---------- 引擎配置域（③-2 Task 1） ----------





    def _handle_put_engines(self, body: bytes) -> None:
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid_json"})
            return
        expected = payload.get("expected_revision")
        if not isinstance(expected, int) or isinstance(expected, bool):
            self._json(400, {"error": "invalid_config",
                             "issues": ["expected_revision must be an integer"]})
            return
        issues = _validate_engines(payload.get("engines"))
        # 0.1.73 P3（K11 别名碰撞登记门禁）：受管引擎声明的别名不得与现有池名、
        # 启用远程上游或启用云模型裸名冲突——409 alias_conflict 零写入。
        if not issues:
            conflicts = _managed_alias_conflicts(self.deps.root, payload.get("engines"))
            if conflicts:
                self._json(409, {"error": "alias_conflict",
                                 "conflicts": conflicts,
                                 "message": "受管本地模型别名与现有池或远程模型冲突"})
                return
        # D4 裁决（#92；ledger S5）：engine×profile 跨源同名硬写禁已删除
        # ——local/<m> 寻址消解；引擎域内唯一（M1）与 fabric- 写禁保留。
        if not issues:
            # 块4 评审 I3：fabric- 池名空间写禁。
            issues = _fabric_namespace_conflicts(payload.get("engines"), "engine")
        if issues:
            self._json(400, {"error": "invalid_config", "issues": issues})
            return
        old_engines = config.read_engines(self.deps.root)["engines"]
        try:
            revision = config.write_engines(self.deps.root, payload["engines"], expected)
        except config.RevisionConflict as exc:
            self._json(409, {"error": "revision_conflict",
                             "current_revision": exc.current_revision})
            return
        # 块5a T4：配置变更不自动重启——owned 引擎声明被改 → 漂移诊断事件
        # （漂移可见；实发继续按旧进程直至显式 stop/start，A08 语义对齐）
        for eid, new_spec in payload["engines"].items():
            old_spec = old_engines.get(eid)
            if old_spec is None or old_spec == new_spec:
                continue
            try:
                kind, _ = self.deps.mgr.classify(eid, old_spec)
            except Exception:  # noqa: BLE001 — 探针失败不影响配置写
                continue
            if kind == "owned":
                self._emit("config", "info", None, 200,
                           "engine_spec_drift（声明与运行态漂移，重启前按旧进程实发）",
                           "配置写不触发自动重启（块5a T4 语义显式化）",
                           f"engine={eid}")
        # 评审 F-1：对称遍历——声明被删除的 owned 引擎同属漂移（最危险形态：
        # 操作者以为引擎已不存在，进程还在跑）。漏发即「漂移可见」承诺失效。
        for eid, old_spec in old_engines.items():
            if eid in payload["engines"]:
                continue
            # REQ-AF-PRESET-04：引擎移除时无条件幂等清理受管 <root>/presets/engines/<eid>.conf
            engine_presets_mod.cleanup_managed_tuning_conf(self.deps.root, eid)
            try:
                kind, _ = self.deps.mgr.classify(eid, old_spec)
            except Exception:  # noqa: BLE001 — 探针失败不影响配置写
                continue
            if kind == "owned":
                self._emit("config", "info", None, 200,
                           "engine_spec_removed_drift（声明已删除而引擎仍运行，重启前按旧进程实发）",
                           "配置写不触发自动重启（块5a T4 语义显式化）",
                           f"engine={eid}")
        self._json(200, {"revision": revision})

    # ---------- 引擎生命周期（③-2 Task 3） ----------
    def _eng_call(self, fn) -> None:
        try:
            self._json(200, fn())
        except engine_mod.EngineOpError as exc:
            self._json(exc.http, {"error": exc.code, "detail": exc.detail, **exc.extra})
            if exc.http == 409:
                # 管理面真实 409（生命周期互斥拒绝）也入异常账（终审 Important）
                self._emit("config", "info", None, 409,
                           f"{exc.code}（生命周期操作并发冲突，稍后重试）",
                           "管理面并发持有生命周期互斥", exc.detail)

    def _handle_engine_action(self, path: str) -> None:
        parts = path.split("/")  # /admin/engines/<id>/<action>
        if len(parts) != 5 or parts[4] not in self._ENGINE_ACTIONS:
            self._json(404, {"error": "not_found", "path": path})
            return
        eid, action = parts[3], parts[4]
        engines_cfg = config.read_engines(self.deps.root)["engines"]
        spec = engines_cfg.get(eid)
        if spec is None:
            self._json(404, {"error": "no_such_engine", "engine": eid})
            return
        self._eng_call(lambda: getattr(self.deps.mgr, action)(eid, spec))

    def _reconcile_with_packs(self) -> dict:
        """块5a T3：reconcile 同时收敛孤儿卸载（removing 记录无 worker）。"""
        out = self.deps.mgr.reconcile(config.read_engines(self.deps.root)["engines"])
        out["actions"] = (out.get("actions") or []) + \
            packs_mod.converge_orphan_uninstalls(self.deps.root, self.deps.mgr)
        return out

    def _handle_engines_switch(self, body: bytes) -> None:
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid_json"})
            return
        target = payload.get("target")
        if not isinstance(target, str) or not target:
            self._json(400, {"error": "invalid_config",
                             "issues": ["target must be an engine id or \"idle\""]})
            return
        self._eng_call(lambda: self.deps.mgr.switch(target, config.read_engines(self.deps.root)["engines"]))

    # ---------- AtlasInfer 分模型全长上下文典配、自定义模式与场景一键启停/切换（0.1.79） ----------

    def _merge_scene_wait_qs(self, payload: dict) -> dict:
        """合并查询参数 ?wait=true&timeout_s=<N> 至场景请求载荷（与请求体等价）。"""
        qs = parse_qs(urlsplit(self.path).query)
        out = dict(payload)
        if "wait" not in out and "wait" in qs:
            w = (qs["wait"][0] or "").strip().lower()
            out["wait"] = w in ("1", "true", "yes")
        if "timeout_s" not in out and "timeout_s" in qs:
            try:
                out["timeout_s"] = float(qs["timeout_s"][0])
            except ValueError:
                pass
        return out

    def _handle_engines_presets_list(self) -> None:
        qs = parse_qs(urlsplit(self.path).query)
        adapter = qs.get("adapter", [None])[0] or None
        model_id = qs.get("model", [None])[0] or None
        try:
            data = engine_presets_mod.list_presets(
                adapter=adapter, model_id=model_id, root=self.deps.root
            )
        except engine_presets_mod.PresetError as exc:
            self._json(exc.http, exc.to_payload(), headers={"Cache-Control": "no-store"})
            return
        self._json(200, data, headers={"Cache-Control": "no-store"})

    def _handle_engines_presets_custom_list(self) -> None:
        qs = parse_qs(urlsplit(self.path).query)
        model_id = qs.get("model", [None])[0] or None
        items = engine_presets_mod.list_custom_presets(self.deps.root, model_id=model_id)
        self._json(200, {"custom_presets": items}, headers={"Cache-Control": "no-store"})

    def _handle_engines_presets_custom_save(self, body: bytes) -> None:
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid_json"}, headers={"Cache-Control": "no-store"})
            return
        try:
            code, data = engine_presets_mod.save_custom_preset(self.deps.root, payload)
        except engine_presets_mod.PresetError as exc:
            self._json(exc.http, exc.to_payload(), headers={"Cache-Control": "no-store"})
            return
        self._json(code, data, headers={"Cache-Control": "no-store"})

    def _handle_engines_presets_custom_delete(self, raw_id: str) -> None:
        from urllib.parse import unquote
        cid = unquote(raw_id).strip("/")
        try:
            code, data = engine_presets_mod.delete_custom_preset(self.deps.root, cid)
        except engine_presets_mod.PresetError as exc:
            self._json(exc.http, exc.to_payload(), headers={"Cache-Control": "no-store"})
            return
        self._json(code, data, headers={"Cache-Control": "no-store"})

    def _handle_engines_preset_detail(self, raw_preset_id: str) -> None:
        from urllib.parse import unquote
        preset_id = unquote(raw_preset_id).strip("/")
        try:
            data = engine_presets_mod.get_preset_detail(preset_id, root=self.deps.root)
        except engine_presets_mod.PresetError as exc:
            self._json(exc.http, exc.to_payload(), headers={"Cache-Control": "no-store"})
            return
        self._json(200, data, headers={"Cache-Control": "no-store"})

    def _handle_engines_presets_plan(self, body: bytes) -> None:
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid_json"}, headers={"Cache-Control": "no-store"})
            return
        if not isinstance(payload, dict):
            self._json(400, {"error": "invalid_preset_schema", "message": "请求体必须为 JSON 对象"},
                       headers={"Cache-Control": "no-store"})
            return
        target = payload.get("preset_id") or payload.get("model_id") or ""
        try:
            data = engine_presets_mod.plan_preset(
                str(target),
                root=self.deps.root,
                host_ram_gib=payload.get("host_ram_gib"),
                gpu_vram_gib=payload.get("gpu_vram_gib"),
                disk_kv_gib=payload.get("disk_kv_gib"),
                max_concurrency=payload.get("max_concurrency"),
                max_context=payload.get("max_context"),
            )
        except engine_presets_mod.PresetError as exc:
            self._json(exc.http, exc.to_payload(), headers={"Cache-Control": "no-store"})
            return
        self._json(200, data, headers={"Cache-Control": "no-store"})

    def _handle_engines_presets_import(self, body: bytes) -> None:
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid_json"}, headers={"Cache-Control": "no-store"})
            return
        try:
            code, data = engine_presets_mod.import_preset(self.deps.root, payload)
        except engine_presets_mod.PresetError as exc:
            self._json(exc.http, exc.to_payload(), headers={"Cache-Control": "no-store"})
            return
        self._json(code, data, headers={"Cache-Control": "no-store"})

    def _handle_engines_presets_switch(self, body: bytes) -> None:
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid_json"}, headers={"Cache-Control": "no-store"})
            return
        try:
            code, data = engine_presets_mod.switch_engine_preset(
                self.deps.root, self.deps.mgr, payload
            )
        except engine_presets_mod.PresetError as exc:
            self._json(exc.http, exc.to_payload(), headers={"Cache-Control": "no-store"})
            return
        self._json(code, data, headers={"Cache-Control": "no-store"})

    def _handle_engines_scenes_status(self) -> None:
        qs = parse_qs(urlsplit(self.path).query)
        gpu_uuid = qs.get("gpu", [None])[0] or None
        try:
            data = self.deps.scene_mgr.scenes_status(gpu_uuid=gpu_uuid)
        except engine_presets_mod.PresetError as exc:
            self._json(exc.http, exc.to_payload(), headers={"Cache-Control": "no-store"})
            return
        self._json(200, data, headers={"Cache-Control": "no-store"})

    def _handle_engines_scenes_start(self, body: bytes) -> None:
        try:
            payload = json.loads(body) if body else {}
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid_json"}, headers={"Cache-Control": "no-store"})
            return
        if not isinstance(payload, dict):
            self._json(400, {"error": "invalid_preset_schema", "message": "请求体必须为 JSON 对象"},
                       headers={"Cache-Control": "no-store"})
            return
        try:
            code, data = self.deps.scene_mgr.start_scene(self._merge_scene_wait_qs(payload))
        except engine_presets_mod.PresetError as exc:
            self._json(exc.http, exc.to_payload(), headers={"Cache-Control": "no-store"})
            return
        self._json(code, data, headers={"Cache-Control": "no-store"})

    def _handle_engines_scenes_stop(self, body: bytes) -> None:
        try:
            payload = json.loads(body) if body else {}
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid_json"}, headers={"Cache-Control": "no-store"})
            return
        if not isinstance(payload, dict):
            self._json(400, {"error": "invalid_preset_schema", "message": "请求体必须为 JSON 对象"},
                       headers={"Cache-Control": "no-store"})
            return
        try:
            code, data = self.deps.scene_mgr.stop_scene(self._merge_scene_wait_qs(payload))
        except engine_presets_mod.PresetError as exc:
            self._json(exc.http, exc.to_payload(), headers={"Cache-Control": "no-store"})
            return
        self._json(code, data, headers={"Cache-Control": "no-store"})

    def _handle_engines_scenes_switch(self, body: bytes) -> None:
        try:
            payload = json.loads(body) if body else {}
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid_json"}, headers={"Cache-Control": "no-store"})
            return
        if not isinstance(payload, dict):
            self._json(400, {"error": "invalid_preset_schema", "message": "请求体必须为 JSON 对象"},
                       headers={"Cache-Control": "no-store"})
            return
        try:
            code, data = self.deps.scene_mgr.switch_scene(self._merge_scene_wait_qs(payload))
        except engine_presets_mod.PresetError as exc:
            self._json(exc.http, exc.to_payload(), headers={"Cache-Control": "no-store"})
            return
        self._json(code, data, headers={"Cache-Control": "no-store"})

    def _handle_engines_scenes_job(self, raw_job_id: str) -> None:
        job_id = raw_job_id.strip("/")
        try:
            data = self.deps.scene_mgr.scene_job_snapshot(job_id)
        except engine_presets_mod.PresetError as exc:
            self._json(exc.http, exc.to_payload(), headers={"Cache-Control": "no-store"})
            return
        self._json(200, data, headers={"Cache-Control": "no-store"})


    def _handle_deploy_search(self) -> None:
        qs = parse_qs(urlsplit(self.path).query)
        q = qs.get("q", [""])[0]
        try:
            page = int(qs.get("page", ["1"])[0])
        except ValueError:
            self._json(400, {"error": "invalid page", "code": "invalid_request"},
                       headers={"Cache-Control": "no-store"})
            return
        result = deploy_wizard_mod.search_models(q=q, page=page)
        code = 400 if result.get("code") == "invalid_request" \
            else (502 if result.get("code") == "search_failed" else 200)
        self._json(code, result, headers={"Cache-Control": "no-store"})


_VALID_GPU_ROLES = ("exclusive", "shared", "none")

# A-ENG3（IF config.py@8c9f490:30 _PROTECTED_ENV_KEYS 基线 + 本块扩展）：launch.env
# 禁止覆盖的子进程环境键。IF 基线：PATH/HOME/CONDA_DEFAULT_ENV/CUDA_VISIBLE_DEVICES/
# PYTHONPATH/LD_LIBRARY_PATH；AF 扩展（块6 T9 任务口径）：LD_* 动态链接面（前缀规则）
# 与 NPU 可见性类（ASCEND_RT_VISIBLE_DEVICES/ASCEND_VISIBLE_DEVICES）。fail-closed：

_PROTECTED_ENV_KEYS = frozenset({
    "PATH", "HOME", "CONDA_DEFAULT_ENV", "PYTHONPATH",  # IF 基线
    "LD_LIBRARY_PATH", "CUDA_VISIBLE_DEVICES",          # IF 基线
    "ASCEND_RT_VISIBLE_DEVICES", "ASCEND_VISIBLE_DEVICES",  # NPU 可见性类（AF 扩展）
})


def _managed_alias_conflicts(root, engines_map) -> list[dict]:
    """0.1.73 P3（K11）：检查受管引擎声明的裸别名是否与现有模型池名、有效远程
    上游模型名或启用云端 provider 模型裸名碰撞。非受管引擎不触发（保留 D4
    跨源同名并存语义）。"""
    if not isinstance(engines_map, dict):
        return []
    managed_models: list[tuple[str, str]] = []
    for eid, spec in engines_map.items():
        if not engine_mod.is_managed_spec(spec):
            continue
        for m in spec.get("models") or []:
            if isinstance(m, str) and m:
                managed_models.append((eid, m))
    if not managed_models:
        return []
    try:
        pool_names = set((config.read_pools(root)["pools"] or {}).keys())
    except Exception:
        pool_names = set()
    remote_models: set[str] = set()
    try:
        upstreams = config.read_effective_upstreams(root)["upstreams"]
        for us in (upstreams or {}).values():
            if isinstance(us, dict):
                for m in us.get("models") or []:
                    if isinstance(m, str) and m:
                        remote_models.add(m)
    except Exception:
        pass
    cloud_models: set[str] = set()
    try:
        cproviders = cloud_mod.read_cloud(root)["providers"]
        for crec in (cproviders or {}).values():
            if isinstance(crec, dict) and crec.get("enabled", True):
                for m in crec.get("enabled_models") or []:
                    if isinstance(m, str) and m:
                        cloud_models.add(m)
                for short in (crec.get("aliases") or {}).keys():
                    if isinstance(short, str) and short:
                        cloud_models.add(short)
    except Exception:
        pass
    conflicts: list[dict] = []
    for eid, m in managed_models:
        if m in pool_names:
            conflicts.append({"engine_id": eid, "model": m, "conflict_with": "pool"})
        elif m in remote_models:
            conflicts.append({"engine_id": eid, "model": m, "conflict_with": "upstream"})
        elif m in cloud_models:
            conflicts.append({"engine_id": eid, "model": m, "conflict_with": "cloud"})
    return conflicts


def _is_protected_env_key(key: str) -> bool:
    """IF 基线集合 + LD_ 前缀（LD_* 动态链接面：LD_PRELOAD/LD_DEBUG 等同类）。"""
    return key in _PROTECTED_ENV_KEYS or key.startswith("LD_")

def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

def _disk_free_mb(root) -> int:
    return shutil.disk_usage(root).free // (1024 * 1024)


# 块4 T4/T5：进程内端点冷却库（401/403 冷却 + 404 隔离 + 半开单飞；
# 键 = selector 派生的端点指纹；重启即清，IF N8 同构）

def _packs_status_record(pid: str, rec: dict, root=None) -> dict:
    out = {
        "pack_id": pid,
        "pack_version": rec.get("pack_version", ""),
        "status": rec.get("status", ""),
        "stage": rec.get("stage", ""),
        "error": rec.get("error"),
        "sandbox_degraded": False,  # E5：沙箱维裁（SBPL macOS 特有）
        "install_path": None,
        "installed_at": rec.get("installed_at"),
        "affected_pools": (_affected_pools_for_models(
            root, (((rec.get("engine_spec") or {}).get("models")) or []))
            if root is not None else []),
    }
    for k in ("reason", "kind", "message", "action"):
        if rec.get(k) is not None:
            out[k] = rec[k]
    return out

def _packs_fail(root, pid: str, rec: dict, *, reason: str, kind: str,
                message: str, action: str) -> None:
    rec.update({"status": "failed", "stage": "failed", "reason": reason,
                "kind": kind, "message": message, "action": action})
    state = packs_mod.read_state(root)["packs"]
    state[pid] = rec
    packs_mod.write_state(root, state)

def _host_platform_key() -> str:
    """条目层平台键（块9 O3 S5）：粗粒度 OS 族 linux/darwin；词汇外 OS 一律
    unknown——不在任何声明内 → 有声明条目拒装（事实不足不猜，与 manifest 层
    detect_platform 的 unknown 处置同纪律）。"""
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform == "darwin":
        return "darwin"
    return "unknown"

def _packs_install_worker(root, pid: str, manifest: dict,
                          image_override: str | None = None,
                          synthetic_placeholder: bool = False,
                          install_opts: dict | None = None) -> None:
    # 后台线程推进 preflight → preparing_runtime → writing_config → installed
    # （记账先于响应：所有权已在受理时落 state；engines.json 写失败 → failed 自解释行）
    def set_stage(stage: str) -> None:
        state = packs_mod.read_state(root)["packs"]
        state[pid]["stage"] = stage
        packs_mod.write_state(root, state)

    try:
        set_stage("preparing_runtime")
        port = _free_tcp_port()
        opts = install_opts or {}
        adapter = opts.get("adapter")
        if adapter == "llama_cpp_metal":
            # 服务端按固定安全模板组装 llama-server Metal 参数（客户端不可注入任意 argv）
            argv = [
                opts["binary_path"],
                "-m", opts["model_path"],
                "--alias", opts["model_alias"],
                "--host", "127.0.0.1",
                "--port", str(port),
                "-c", str(opts["ctx_size"]),
                "-ngl", "99",
                "--device", "MTL0",
                "-lv", "4",
            ]
            spec = {
                "type": "generic",
                "managed_adapter": "llama_cpp_metal",
                "task": manifest.get("capability") or "llm",
                "models": [opts["model_alias"]],
                "port": port,
                "gpu_role": "exclusive",
                "anthropic_native": True,
                "openai_native": True,
                "verify_served_model": True,
                "device": {
                    "domain": device_contract.UNIFIED_MEMORY_DOMAIN,
                    "peak_memory_bytes": opts["peak_memory_bytes"],
                },
                "assets": {
                    "binary": {"path": opts["binary_path"], "sha256": opts["binary_sha256"]},
                    "model": {"path": opts["model_path"], "sha256": opts["model_sha256"]},
                },
                "launch": {"argv": argv},
                "params": {"ctx_size": opts["ctx_size"], "batch_size": 512},
                "ready_timeout": 60,
            }
        elif adapter == "atlasinfer":
            admin_port = opts.get("admin_port")
            if admin_port is None:
                admin_port = _free_tcp_port()
                while admin_port == port:
                    admin_port = _free_tcp_port()
            spec = packs_mod.build_engine_spec(
                manifest, engine_id=pid, port=port,
                image_override=image_override,
                synthetic_placeholder=synthetic_placeholder)
            spec.update({
                "managed_adapter": "atlasinfer",
                "task": manifest.get("capability") or "llm",
                "models": [opts["model_alias"]],
                "container_port": 8080,
                "admin_port": admin_port,
                "admin_container_port": 8081,
                "pull_policy": "never",
                "anthropic_native": True,
                "openai_native": True,
                "verify_served_model": True,
                "device": opts["device"],
                "assets": {
                    "model": {"path": opts["model_path"], "sha256": opts["model_sha256"]},
                },
                "params": {"ctx_size": opts["ctx_size"], "batch_size": 512},
                "ready_timeout": 120,
            })
            if isinstance(opts.get("occupancy_policy"), dict):
                spec["occupancy_policy"] = opts["occupancy_policy"]
        elif (manifest.get("runtime") or {}).get("engine") == "docker":
            # 块9 O3 S5：容器形态——镜像 override 优先（R-O3-2），catalog 永不
            # 回写；S3b-3：占位旗标随桥落 spec（发射期 --pull=never 依据）
            spec = packs_mod.build_engine_spec(
                manifest, engine_id=pid, port=port,
                image_override=image_override,
                synthetic_placeholder=synthetic_placeholder)
        else:
            argv = [a.replace("{python}", sys.executable).replace("{port}", str(port))
                    for a in manifest["runtime"]["launch_argv"]]
            spec = packs_mod.build_engine_spec(manifest, engine_id=pid, port=port, argv=argv)
        set_stage("writing_config")
        for _ in range(3):
            view = config.read_engines(root)
            engines = dict(view["engines"])
            if pid in engines:
                # 终审 C2 兜底：受理后同名声明并发出现 → 绝不覆盖
                _packs_fail(root, pid, {"pack_version": manifest["pack_version"],
                                        "installed_at": None},
                            reason="engine_id_occupied", kind="conflict",
                            message="engines.json 已有同名引擎声明（与受理时并发出现）",
                            action="移除同名引擎后重试")
                return
            engines[pid] = spec
            issues = _validate_engines(engines)
            # D4 裁决（#92；ledger S5）：包引擎×profile 跨源同名硬写禁已删除
            # ——local/<m> 寻址消解；引擎域内唯一（M1）仍由 _validate_engines 守
            #（残余失败面 = 装配 spec 域内校验，reason 随之改名）。
            if issues:
                _packs_fail(root, pid, {"pack_version": manifest["pack_version"],
                                        "installed_at": None},
                            reason="engine_spec_invalid", kind="conflict",
                            message="；".join(issues),
                            action="修正装配 spec 后重试")
                return
            try:
                config.write_engines(root, engines, view["revision"])
                break
            except config.RevisionConflict:
                continue
        else:
            raise RuntimeError("engines CAS contention")
        state = packs_mod.read_state(root)["packs"]
        state[pid].update({"stage": "installed", "status": "installed",
                           "installed_at": int(time.time()), "port": port,
                           # 所有权快照（终审 C2）：卸载只删与此逐字相等的声明
                           "engine_spec": spec})
        packs_mod.write_state(root, state)
    except Exception as exc:  # noqa: BLE001 — 状态机终态必须落盘
        _packs_fail(root, pid, packs_mod.read_state(root)["packs"].get(pid, {}),
                    reason="install_error", kind="unknown",
                    message=str(exc), action="检查日志后重试")


# S3b-1/S3c-3（R-O3-7 v1 口径）：bind-mount 宿主路径 denylist 实现收敛于
# engines.py（bind_mount_host_issues/bind_mount_launch_issues）——写路径校验
# 与发射重检共用同一实现（S3c-2 单一事实源）。

def _valid_health_request_target(hu: str) -> bool:
    """A-ENG5 安全评审 M1：health_url 是 HTTP request-target——原始空格与
    控制字符拒绝（request line 注入面）、非 ASCII 必须百分号编码（raw 非
    ASCII 非合法 request-target）。写入侧 400 拒绝；探测期同类残错由
    engines.probe_health 映射为非就绪（不逃逸回滚机制）。"""
    try:
        hu.encode("ascii")
    except UnicodeEncodeError:
        return False
    return all(ord(c) > 0x20 and ord(c) != 0x7F for c in hu)

def _validate_engines(engines) -> list[str]:
    if not isinstance(engines, dict):
        return ["engines must be an object"]
    issues: list[str] = []
    ports: dict[int, str] = {}
    models_seen: dict[str, str] = {}
    for eid, spec in engines.items():
        if not isinstance(eid, str) or not eid:
            issues.append("engine id must be a non-empty string")
            continue
        if eid == "idle":
            issues.append("engine id 'idle' is reserved（switch 逃生保留字）")  # M4
        if not isinstance(spec, dict):
            issues.append(f"{eid}: engine must be an object")
            continue
        if not isinstance(spec.get("type"), str) or not spec["type"]:
            issues.append(f"{eid}: type must be a non-empty string")
        models = spec.get("models")
        if not isinstance(models, list) or not models or \
                not all(isinstance(m, str) and m for m in models):
            issues.append(f"{eid}: models must be a non-empty list of strings")
        else:
            for m in models:  # M1：引擎间模型重复 fail-closed（路由不得静默先到者优先）
                if m in models_seen:
                    issues.append(f"model_conflict: {m} declared in engines "
                                  f"{models_seen[m]} and {eid}")
                else:
                    models_seen[m] = eid
        port = spec.get("port")
        if isinstance(port, bool) or not isinstance(port, int) or not (1024 <= port <= 65535):
            issues.append(f"{eid}: port must be an integer in [1024, 65535]")
        elif port in ports:
            issues.append(f"port_conflict: {eid} and {ports[port]} share port {port}")
        else:
            ports[port] = eid
        if spec.get("gpu_role") not in _VALID_GPU_ROLES:
            issues.append(f"{eid}: gpu_role must be one of exclusive/shared/none")
        # 块11 O5 缺口4（S4，R-O5-3）：可选结构化 params——ctx_size/batch_size
        # 两键齐备、各为正 int（bool 拒），未知键拒；params 缺省校验面零改动
        #（无 params 行为逐字节不变，既有全量回归守护）。启动器消费见
        # engines.resolve_launch_argv（docker 形态本版本不消费 params——
        # 容器发射参数由 image/volumes/env 表达）。
        params = spec.get("params")
        if params is not None:
            if not isinstance(params, dict):
                issues.append(f"{eid}: params must be an object")
            else:
                unknown = sorted(set(params) - {"ctx_size", "batch_size"})
                if unknown:
                    issues.append(f"{eid}: params has unknown keys {unknown} "
                                  "(allowed: ctx_size, batch_size)")
                for key in ("ctx_size", "batch_size"):
                    v = params.get(key)
                    if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
                        issues.append(f"{eid}: params.{key} must be an integer > 0")
        # 块9 O3 S3（5b T1 + F-1/F-2 收编）：按类型条件必填——type:"docker" 走
        # 容器字段校验（image 必填、launch 互斥、volumes host 绝对路径）；进程
        # 形态校验行为零改动（R-O3-5：解析面按类型分派）。port/models 校验在
        # 上方对所有形态无条件生效（docker 必填 port/models 由同一门承担）。
        if spec.get("type") == "docker":
            image = spec.get("image")
            if not isinstance(image, str) or not image:
                issues.append(f"{eid}: docker 形态 image 必须是非空字符串")
            # 块13 #8（O3 :147c 延窗收口）：可选 container_port——容器内侧
            # 端口（真镜像固定内部端口接入）；缺省=port 零行为变化。容器
            # 侧端口不入宿主 port 冲突表（两容器可同内部端口）。
            cp = spec.get("container_port")
            if cp is not None:
                if isinstance(cp, bool) or not isinstance(cp, int) \
                        or not (1 <= cp <= 65535):
                    issues.append(
                        f"{eid}: container_port must be an integer in [1, 65535]")
            if "launch" in spec:  # 与 docker 互斥（同现 400）
                issues.append(
                    f"{eid}: docker 形态与 launch 互斥（容器发射参数由 "
                    "image/volumes/env 表达）")
            volumes = spec.get("volumes")
            if volumes is not None:
                if not isinstance(volumes, list):
                    issues.append(f"{eid}: volumes must be a list")
                else:
                    for i, vol in enumerate(volumes):
                        if not isinstance(vol, dict):
                            issues.append(f"{eid}: volumes[{i}] must be an object")
                            continue
                        host, container = vol.get("host"), vol.get("container")
                        if not isinstance(host, str) or not host:
                            issues.append(
                                f"{eid}: volumes[{i}].host must be a non-empty string")
                        elif not os.path.isabs(host):
                            issues.append(
                                f"{eid}: volumes[{i}].host must be an absolute path")
                        else:
                            # S3c-1：--mount 字段文法（`:` `,` 空白拒——校验串
                            # 必须等于 Docker 消费的字段）
                            field_issue = engine_mod.mount_field_issue(host)
                            if field_issue:
                                issues.append(
                                    f"{eid}: volumes[{i}].host {field_issue}")
                            else:
                                # S3b-1/S3c-3（R-O3-7）：根/socket/运行时
                                # socket/系统目录 denylist（realpath 归一后
                                # 判定，含 symlink 解析）
                                for issue in engine_mod.bind_mount_host_issues(host):
                                    issues.append(
                                        f"{eid}: volumes[{i}].host {issue}")
                        if not isinstance(container, str) or not container:
                            issues.append(
                                f"{eid}: volumes[{i}].container must be "
                                "a non-empty string")
                        elif not os.path.isabs(container):
                            # S3c-1：容器目的地必须绝对路径（--mount target）
                            issues.append(
                                f"{eid}: volumes[{i}].container must be "
                                "an absolute path")
                        else:
                            field_issue = engine_mod.mount_field_issue(container)
                            if field_issue:
                                issues.append(
                                    f"{eid}: volumes[{i}].container {field_issue}")
                        if "ro" in vol and not isinstance(vol["ro"], bool):
                            issues.append(f"{eid}: volumes[{i}].ro must be a boolean")
            env = spec.get("env")
            if env is not None:
                if not isinstance(env, dict) or not all(
                        isinstance(k, str) and isinstance(v, str)
                        for k, v in env.items()):
                    issues.append(f"{eid}: env must be an object of string to string")
                else:
                    # S3c-4 + S3d-5：env 键文法（严格标识符）先于保护键检查；
                    # 不回显原始键串（日志注入/泄漏面）——只报计数 + 期望文法
                    bad_key_count = sum(1 for k in env
                                        if not packs_mod.env_key_valid(k))
                    if bad_key_count:
                        issues.append(
                            f"{eid}: env 有 {bad_key_count} 个键不符合 "
                            f"[A-Za-z_][A-Za-z0-9_]* 文法（键内容不予回显）")
                    # S3b-2：容器 env 与 launch.env 同边界（A-ENG3 同规）——
                    # 启动链路/加速设备可见性键不开放容器声明覆盖
                    hits = sorted(k for k in env if _is_protected_env_key(k))
                    if hits:
                        issues.append(
                            f"{eid}: env 保护键禁止覆盖: {', '.join(hits)}"
                            "（IF config.py@8c9f490:776-782 同规；"
                            "运行链路/设备可见性键不开放声明覆盖）")
            sp = spec.get("synthetic_placeholder")  # S3b-3：发射期 --pull=never 依据
            if sp is not None and not isinstance(sp, bool):
                issues.append(f"{eid}: synthetic_placeholder must be a boolean")
            pp = spec.get("pull_policy")  # S3e-2(a)：no-pull 持久字段
            if pp is not None and pp != "never":
                issues.append(f"{eid}: pull_policy 仅支持 \"never\"")
        else:
            launch = spec.get("launch")
            if not isinstance(launch, dict) or not isinstance(launch.get("argv"), list) or \
                    not launch["argv"] or not all(isinstance(a, str) and a for a in launch["argv"]):
                issues.append(f"{eid}: launch.argv must be a non-empty list of strings")
            else:
                env = launch.get("env", {})
                if not isinstance(env, dict) or not all(
                        isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
                    issues.append(f"{eid}: launch.env must be an object of string to string")
                else:
                    hits = sorted(k for k in env if _is_protected_env_key(k))
                    if hits:  # A-ENG3：保护键覆盖 fail-closed（错误列出拒绝键）
                        issues.append(
                            f"{eid}: launch.env 保护键禁止覆盖: {', '.join(hits)}"
                            "（IF config.py@8c9f490:776-782 同规；"
                            "运行链路/设备可见性键不开放声明覆盖）")
        sleep = spec.get("sleep")
        if sleep is not None and \
                (not isinstance(sleep, dict) or not isinstance(sleep.get("enabled"), bool)):
            issues.append(f"{eid}: sleep must be an object with boolean enabled")
        rt = spec.get("ready_timeout")  # M3：类型化——非数字会在账本写入后 ValueError 漏杀子进程
        if rt is not None and (isinstance(rt, bool) or not isinstance(rt, int) or rt < 1):
            issues.append(f"{eid}: ready_timeout must be a positive integer")
        iot = spec.get("idle_timeout_s")  # S9：可选，正整数秒（缺省无到期归还）
        if iot is not None and (isinstance(iot, bool) or not isinstance(iot, int)
                                or iot < 1):
            issues.append(f"{eid}: idle_timeout_s must be a positive integer")
        api_key = spec.get("api_key")
        if api_key is not None and not isinstance(api_key, str):
            issues.append(f"{eid}: api_key must be a string")
        an = spec.get("anthropic_native")  # 0.1.6 桥：缺省容忍，非 bool 拒绝
        if an is not None and not isinstance(an, bool):
            issues.append(f"{eid}: anthropic_native must be a boolean")
        on = spec.get("openai_native")  # 0.1.71 G4：双协议原生本地引擎直通开关
        if on is not None and not isinstance(on, bool):
            issues.append(f"{eid}: openai_native must be a boolean")
        ma = spec.get("managed_adapter")  # 0.1.72 P2：受管引擎适配器类型
        if ma is not None and ma not in ("llama_cpp_metal", "atlasinfer"):
            issues.append(f"{eid}: managed_adapter must be 'llama_cpp_metal' or 'atlasinfer'")
        vsm = spec.get("verify_served_model")
        if vsm is not None and not isinstance(vsm, bool):
            issues.append(f"{eid}: verify_served_model must be a boolean")
        task_v = spec.get("task")
        if task_v is not None and task_v not in packs_mod.CAPABILITIES:
            issues.append(f"{eid}: task must be one of {packs_mod.CAPABILITIES}")
        pool_m = spec.get("pool_managed")
        if pool_m is not None and not isinstance(pool_m, bool):
            issues.append(f"{eid}: pool_managed must be a boolean")
        elif pool_m is True and (task_v or "llm") != "llm":
            issues.append(f"{eid}: pool_managed 仅支持 task=llm 的本地引擎（当前 task={task_v}）")
        ap = spec.get("admin_port")
        if ap is not None and (isinstance(ap, bool) or not isinstance(ap, int)
                               or not (1 <= ap <= 65535)):
            issues.append(f"{eid}: admin_port must be an integer in 1..65535")
        acp = spec.get("admin_container_port")
        if acp is not None and (isinstance(acp, bool) or not isinstance(acp, int)
                                or not (1 <= acp <= 65535)):
            issues.append(f"{eid}: admin_container_port must be an integer in 1..65535")
        occ_pol = spec.get("occupancy_policy")
        if occ_pol is not None:
            if not isinstance(occ_pol, dict):
                issues.append(f"{eid}: occupancy_policy must be an object")
            else:
                ag = occ_pol.get("allow_desktop_gui")
                if ag is not None and not isinstance(ag, bool):
                    issues.append(f"{eid}: occupancy_policy.allow_desktop_gui must be a boolean")
                cap = occ_pol.get("max_desktop_process_mib")
                if cap is not None and (isinstance(cap, bool) or not isinstance(cap, int)
                                        or not (1 <= cap <= 4096)):
                    issues.append(f"{eid}: occupancy_policy.max_desktop_process_mib must be int in 1..4096")
        assets_v = spec.get("assets")
        if assets_v is not None:
            if not isinstance(assets_v, dict):
                issues.append(f"{eid}: assets must be an object")
            else:
                for role, aitem in assets_v.items():
                    if not isinstance(aitem, dict) or not isinstance(aitem.get("path"), str) \
                            or not os.path.isabs(aitem["path"]):
                        issues.append(f"{eid}: assets.{role}.path must be an absolute path")
                    sha = aitem.get("sha256") if isinstance(aitem, dict) else None
                    if sha is not None and (not isinstance(sha, str)
                                            or not readiness._SHA256_RE.fullmatch(sha.strip())):
                        issues.append(f"{eid}: assets.{role}.sha256 must be 64-hex string")
        pm = spec.get("preset_meta")
        if pm is not None and not isinstance(pm, dict):
            issues.append(f"{eid}: preset_meta must be an object")
        hu = spec.get("health_url")  # A-ENG5：可选健康端点覆盖（相对路径）
        if hu is not None and (
                not isinstance(hu, str) or not hu.startswith("/")
                or hu.startswith("//") or len(hu) < 2
                or not _valid_health_request_target(hu)):
            issues.append(
                f"{eid}: health_url must be a relative request-target starting"
                " with '/'（探活端点覆盖；绝对/协议相对 URL、原始空格/控制"
                "字符、未编码非 ASCII 拒绝——探针只打引擎本机端口）")
    return issues


def engine_pool_catalog_eligible(eid: str, spec: dict) -> bool:
    """0.1.86：本地引擎进入模型池目录（/admin/pools/catalog）的纯配置面准入判定。

    配置与可用态分离：不要求引擎已启动上线，只要显式开启 pool_managed=True、
    task 为 llm（缺省按 llm）且单引擎配置通过 _validate_engines（具备完整可启停配置），
    即可编排进模型池。"""
    if not isinstance(eid, str) or not eid or not isinstance(spec, dict):
        return False
    if spec.get("pool_managed") is not True:
        return False
    if (spec.get("task") or "llm") != "llm":
        return False
    return len(_validate_engines({eid: spec})) == 0
