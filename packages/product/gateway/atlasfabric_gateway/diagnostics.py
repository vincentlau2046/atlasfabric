"""只读诊断（Q07，0.1.42 T3a，工作单 39cc）：GET /admin/diagnostics 的
7 域聚合构建。严格只读零副作用（纯文件读+内存投影，不 spawn 不写盘）；
每条异常项携带 next_step（可操作指引，含控制台路由提示形如 #/settings）。

依赖纪律：stdlib + config 等叶读口 + 显式入参——禁反向 import
server.py / pools_http.py（与 responses.py 同则）；池域 handler 经
pools_http/server 组装入参调用本件。cloud 元数据只做计数与名字面呈现
（掩码纪律：零 token/零密钥材料，R-O4-2 同族）。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

DOMAIN_KEYS = ("runtime", "gateway", "config_refs", "engines",
               "cloud", "storage", "tray")

_WINDOW_HINT = "修正或删除悬空候选（控制台 #/settings 导入或 /admin/pools 编辑；或 /admin/pools PUT 修形）"


def _item(check: str, ok: bool, detail: str,
          next_step: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"check": check, "ok": ok, "detail": detail}
    if next_step and not ok:
        out["next_step"] = next_step
    return out


def _domain(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"ok": all(it["ok"] for it in items), "items": items}


def domain_runtime(*, gateway_version: str, marker_version: str | None,
                   python_source: str) -> dict[str, Any]:
    items = [_item("gateway_version", bool(gateway_version),
                   f"atlasfabric_gateway {gateway_version or '(未知)'}")]
    items.append(_item(
        "runtime_marker",
        marker_version is not None,
        (f"runtime marker = {marker_version}" if marker_version is not None
         else "runtime marker 缺失（fresh root 首启前为 null 属正常；已起服仍缺=安装不完整）"),
        "重装产品包（npm install @atlaswork/atlasfabric@<版本>）或检查 root/runtime/"
        "<platform>/.extracted 是否在位"))
    items.append(_item("python_source", bool(python_source),
                       f"python 解析源 = {python_source or '(未知)'}"))
    return _domain(items)


def domain_gateway(*, lock: dict | None, holder_alive: bool) -> dict[str, Any]:
    if lock is None:
        return _domain([_item(
            "gateway_lock", False, "gateway.lock 缺失（网关未以 start 形态运行或锁被清除）",
            "atlasfabric start 起服；运行实例归属存疑时先 atlasfabric doctor 核对")])
    pid_ok = bool(lock.get("pid")) and holder_alive
    items = [
        _item("lock_present", True, f"lock pid={lock.get('pid')} port={lock.get('port')}"),
        _item("holder_alive", pid_ok,
              (f"持有进程 {lock.get('pid')} 存活" if pid_ok
               else f"持有进程 {lock.get('pid')} 已死（陈旧锁）"),
              "陈旧锁清理：atlasfabric stop 幂等清理或删除 root/gateway.lock 后重启"),
    ]
    return _domain(items)


def domain_config_refs(*, pools_cfg: dict[str, Any],
                       cloud_providers: dict[str, Any],
                       profiles: dict[str, Any]) -> dict[str, Any]:
    # 0.1.47 后收口：解析失败项带修复建议（Q07 契约「异常项带 next_step」
    # 的既有缺口——_item 仅在 ok=False 时输出该键，正常态零渲染）。
    _parse_repair = ("域文件损坏（fail-closed 拒读）：检查网关日志与盘上文件；"
                     "恢复后经控制台 #/settings 导入面或管理 API 重提交")
    items: list[dict[str, Any]] = [
        _item("pools_config_parses", isinstance(pools_cfg, dict),
              f"pools 配置解析 {'OK' if isinstance(pools_cfg, dict) else '失败'}"
              f"（{len(pools_cfg) if isinstance(pools_cfg, dict) else 0} 池）",
              _parse_repair),
        _item("cloud_config_parses", isinstance(cloud_providers, dict),
              f"cloud 配置解析 {'OK' if isinstance(cloud_providers, dict) else '失败'}"
              f"（{len(cloud_providers) if isinstance(cloud_providers, dict) else 0} provider）",
              _parse_repair),
    ]
    dangling: list[str] = []
    for pool_name, pool in (pools_cfg or {}).items():
        for cand in (pool or {}).get("candidates") or []:
            if not isinstance(cand, dict):
                continue
            kind, target = cand.get("kind"), cand.get("provider") or cand.get("profile")
            if kind == "cloud" and target and target not in (cloud_providers or {}):
                dangling.append(f"pool {pool_name} 候选 {cand.get('id')} → cloud provider {target} 不存在")
            if kind == "profile" and target and target not in (profiles or {}):
                dangling.append(f"pool {pool_name} 候选 {cand.get('id')} → profile {target} 不存在")
    items.append(_item(
        "pool_reference_integrity", not dangling,
        ("全部池候选引用可解析" if not dangling else "；".join(dangling)),
        _WINDOW_HINT))
    return _domain(items)


def domain_engines(*, engines_cfg: dict[str, Any],
                   engine_states: dict[str, Any]) -> dict[str, Any]:
    cfg_ok = isinstance(engines_cfg, dict)
    items = [_item("engines_config", cfg_ok,
                   f"engines 配置解析 {'OK' if cfg_ok else '失败'}"
                   f"（{len(engines_cfg) if cfg_ok else 0} 引擎）")]
    ready = [eid for eid, st in (engine_states or {}).items()
             if isinstance(st, dict) and st.get("state") == "ready"]
    items.append(_item(
        "engine_states", True,
        f"运行态：{len(ready)}/{len(engine_states or {})} ready"
        + ("（无实例——本地推理未部署属正常空态）" if not (engine_states or {}) else "")))
    return _domain(items)


def domain_cloud(*, providers: dict[str, Any], oauth_account_count: int,
                 oauth_expired_count: int, cooldown_count: int) -> dict[str, Any]:
    enabled = [n for n, p in (providers or {}).items()
               if isinstance(p, dict) and p.get("enabled") is not False]
    enabled_names = "、".join(sorted(enabled)) if enabled else "（无启用 provider）"
    items = [
        _item("providers", True,
              f"{len(providers or {})} provider（启用 {len(enabled)}：{enabled_names}）"
              if enabled else f"{len(providers or {})} provider（启用 0——首次接入引导见控制台 #/cloud）"),
        _item("oauth_accounts", True,
              f"{oauth_account_count} 个 OAuth 账号（过期 {oauth_expired_count}；掩码清单不含 token）"),
        _item("oauth_cooldowns", cooldown_count == 0,
              (f"{cooldown_count} 个账号冷却中（429 联动，自动恢复）" if cooldown_count
               else "无冷却中账号"),
              "冷却自动恢复；持续冷却=上游限流，检查配额或增补账号"),
    ]
    return _domain(items)


def domain_storage(*, root: Path, integrity: dict[str, str]) -> dict[str, Any]:
    db = root / "data" / "requests.db"
    items = [_item("request_log_db", db.is_file(),
                   (f"requests.db 在位（{db.stat().st_size} bytes）" if db.is_file()
                    else "data/requests.db 缺失（尚未有请求或存储目录异常）"),
                   "atlasfabric doctor 检查 root 布局；需要时 init 重建（不动既有配置）")]
    # Q14（0.1.47 T3）告警分类对齐 config-domain-effect-matrix.md 外部直改节 +
    # 控制台 IntegrityCard 告警集合：仅 external_unversioned（坏候选）与
    # corrupted（损坏 fail-closed）告警；unknown（新根/未部署/无基线可核）与
    # external_versioned（合法外部原子替换）不告警——干净首启不得假报「外部直改」
    # （0.1.46 随包文档干净环境首通演练实发：六域全 unknown → 顶层 ok:false）。
    alarm = {d: st for d, st in (integrity or {}).items()
             if st in ("external_unversioned", "corrupted")}
    info = {d: st for d, st in (integrity or {}).items()
            if st != "ok" and d not in alarm}
    if alarm:
        detail = ("配置完整性告警域："
                  + "；".join(f"{d}={st}" for d, st in sorted(alarm.items())))
    elif info:
        detail = ("配置完整性 OK（非告警态："
                  + "；".join(f"{d}={st}" for d, st in sorted(info.items()))
                  + "）")
    else:
        detail = "配置完整性 OK（.integrity.json 全域 ok）"
    items.append(_item(
        "config_integrity", not alarm, detail,
        "坏候选/损坏域经控制台 #/settings 导入面重新收编，或 /admin/config 版本核对后恢复"))
    return _domain(items)


def domain_tray(*, env: dict[str, str] | None = None,
                helper_path: str | None = None) -> dict[str, Any]:
    env = env if env is not None else dict(os.environ)
    headless = not env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY")
    items = [_item(
        "tray_helper",
        (helper_path is not None) or headless,
        ("托盘 helper 在场（" + helper_path + "）" if helper_path
         else ("无头环境——托盘自检自跳过（正常）" if headless
               else "托盘 helper 缺席（桌面会话但未安装/精简安装）")),
        None if (helper_path is not None or headless)
        else "安装完整产品包或 atlasfabric tray 手动拉起（独立伴侣进程，不控非自有网关）")]
    items.append(_item(
        "tray_companion_scope", True,
        "托盘伴侣为独立进程（只读分型 R-O6-3）；伴侣进程存活不在网关内省面——"
        "ps 查 af-tray-helper"))
    return _domain(items)


def build_diagnostics(*, gateway_version: str, marker_version: str | None,
                      python_source: str, lock: dict | None,
                      holder_alive: bool,
                      pools_cfg: dict[str, Any], cloud_providers: dict[str, Any],
                      profiles: dict[str, Any], engines_cfg: dict[str, Any],
                      engine_states: dict[str, Any], oauth_account_count: int,
                      oauth_expired_count: int, cooldown_count: int,
                      root: Path, integrity: dict[str, str],
                      env: dict[str, str] | None = None,
                      helper_path: str | None = None) -> dict[str, Any]:
    domains = {
        "runtime": domain_runtime(gateway_version=gateway_version,
                                  marker_version=marker_version,
                                  python_source=python_source),
        "gateway": domain_gateway(lock=lock, holder_alive=holder_alive),
        "config_refs": domain_config_refs(pools_cfg=pools_cfg,
                                          cloud_providers=cloud_providers,
                                          profiles=profiles),
        "engines": domain_engines(engines_cfg=engines_cfg,
                                  engine_states=engine_states),
        "cloud": domain_cloud(providers=cloud_providers,
                              oauth_account_count=oauth_account_count,
                              oauth_expired_count=oauth_expired_count,
                              cooldown_count=cooldown_count),
        "storage": domain_storage(root=root, integrity=integrity),
        "tray": domain_tray(env=env, helper_path=helper_path),
    }
    return {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
            "domains": domains,
            "ok": all(d["ok"] for d in domains.values())}


def read_runtime_marker(root: Path) -> str | None:
    """root/runtime/*/​.extracted 版本戳（bin runtimeMarkerVersion 同语义；
    缺失/多 runtime 取字典序最新——多代并存时以最新为准）。"""
    base = root / "runtime"
    if not base.is_dir():
        return None
    versions = []
    for child in base.iterdir():
        marker = child / ".extracted"
        if marker.is_file():
            try:
                versions.append(marker.read_text(encoding="utf-8").strip())
            except OSError:
                continue
    return max(versions) if versions else None
