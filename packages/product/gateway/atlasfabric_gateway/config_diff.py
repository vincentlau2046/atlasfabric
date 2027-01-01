# 终审 I16（计划 §A3 用户第三批裁决补充）：`atlasfabric config` 子命令实现域——
# 两级配置对比：① 本机 vs 当前版本 schema/模板升级漂移；② 跨端脱敏导出对比
# （profiles 明文可携、bindings 只出形状、keys/secrets 只出截断指纹）。
# 仅供 CLI 读取，不做任何写动作（导出文件写盘除外，0600）。
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from . import config, __version__

_CONFIG_TEMPLATES = Path(__file__).parent / "config_templates"

# keys.json 模板是 PUT payload 形（含 key 值字段）；存储形按 A2 值外移语义
# 把 key 视作 key_digest——对照前两侧同形归一（已知演进，非漂移）。
_TEMPLATE_FIELD_FIXUPS = {"keys.json": {"key": "key_digest"}}


def _digest(value: str) -> str:
    # 截断指纹（16 hex）：足以对账是否同值，不携带完整摘要（彩虹表面收窄）
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _secrets_refs(root: Path) -> list[str]:
    base = root / "secrets"
    if not base.exists():
        return []
    return sorted(p.relative_to(base).as_posix()
                  for p in base.rglob("*") if p.is_file())


def redacted_export(root: Path) -> dict[str, Any]:
    """跨端脱敏导出（§A3 二级前置）。

    - profiles 明文可携：本域无凭据值（credential_ref 只是引用名），端点无关
      字段（models/kind/ingress/enabled/note）原样携带，供他端逐字段对比；
    - bindings 只出形状：字段名集 + host_scope，端点 URL 值不出境
      （端点常含源机回环/内网主机名，跨端本就不可比值）；
    - keys/secrets 只出截断指纹：原始值与完整摘要均不出境。"""
    profs = config.read_profiles(root)["profiles"]
    bnds = config.read_bindings(root)["bindings"]
    keys = config.read_keys(root)["keys"]
    out: dict[str, Any] = {
        "atlasfabric_export": 1,
        "version": __version__,
        "profiles": {pid: dict(spec) for pid, spec in profs.items()},
        "bindings": {pid: {"fields": sorted(spec),
                           "host_scope": spec.get("host_scope")}
                     for pid, spec in bnds.items()},
        "keys": [{"id": k.get("id"),
                  "digest": _digest(config.key_value(root, k) or ""),
                  "enabled": k.get("enabled", True)} for k in keys],
        "secrets": {},
    }
    for ref in _secrets_refs(root):
        value = config.read_secret(root, ref)
        out["secrets"][ref] = _digest(value) if value else ""
    # Phase 6 N4（AC-30c）：S1 脱敏导出附带网络策略形状（绝不含代理凭据明文或原始私网秘密）
    from . import network_config
    ncfg = network_config.load_network_config(root)
    if ncfg.exists:
        out["network"] = {
            "schema_version": 1,
            "valid": ncfg.valid,
            "mode": ncfg.proxy_mode,
            "no_proxy_count": len(ncfg.no_proxy),
            "ca_bundle": ncfg.ca_bundle,
            "credential_set": bool(ncfg.credential_ref),
            "providers": {k: {"proxy_mode": v} for k, v in ncfg.providers},
        }
    return out


def _entry_fields(entries: Any) -> set:
    fields: set = set()
    if isinstance(entries, dict):
        vals = entries.values()
    elif isinstance(entries, list):
        vals = entries
    else:
        return fields
    for e in vals:
        if isinstance(e, dict):
            fields |= set(e)
    return fields


def _fixup_fields(name: str, fields: set) -> set:
    fix = _TEMPLATE_FIELD_FIXUPS.get(name, {})
    return {fix.get(f, f) for f in fields}


def _template_fields(name: str) -> set:
    data = json.loads((_CONFIG_TEMPLATES / name).read_text(encoding="utf-8"))
    if name == "keys.json":
        return _fixup_fields(name, _entry_fields(data.get("keys", [])))
    if name in ("profiles.json", "bindings.json"):
        return _entry_fields(data.get(name[:-5], {}))
    return set(data) if isinstance(data, dict) else set()


def _local_fields(name: str, data: dict) -> set:
    if name == "keys.json":
        return _fixup_fields(name, _entry_fields(data.get("keys", [])))
    if name in ("profiles.json", "bindings.json"):
        return _entry_fields(data.get(name[:-5], {}))
    return set(data) if isinstance(data, dict) else set()


def schema_drift(root: Path) -> tuple[list[str], list[str]]:
    """本机 vs 当前版本 schema/模板（§A3 一级）。

    drift（exit 1 依据）：逐配置文件过当前版本 schema 校验（损坏/未知字段
    ——升级后 fail-closed 拒启动的形态）；info（参考行，不计入退出码）：
    与包内模板的字段集对照（模板含本机缺省字段=新版本可选项提示；
    本机含模板外字段=schema 允许的本地专有字段）。"""
    # 延迟导入：server 持有 _validate_*（schema 唯一事实源），避免 CLI 空转全量
    from .config_handlers import _validate_bindings, _validate_keys, _validate_profiles

    checks = (
        ("profiles.json",
         lambda d: _validate_profiles(d.get("profiles", {}))),
        ("bindings.json",
         lambda d: _validate_bindings(d.get("bindings", {}))),
        ("keys.json",
         lambda d: _validate_keys(d.get("keys", []))),
    )
    drift: list[str] = []
    info: list[str] = []
    for name, validate in checks:
        path = root / "config" / name
        if not path.exists():
            info.append(f"info: {name} 缺席（init 或首启生成）")
            continue
        try:
            data = config._read_json(path)
        except config.ConfigError as exc:
            drift.append(f"drift: {name} 无法解析：{exc}")
            continue
        issues = validate(data)
        drift.extend(f"drift: {name} {i}" for i in issues)
        tpl = _template_fields(name)
        loc = _local_fields(name, data)
        missing, extra = sorted(tpl - loc), sorted(loc - tpl)
        if missing:
            info.append(f"info: {name} 模板含本机缺省字段 {missing}"
                        "（schema 允许可省略）")
        if extra:
            info.append(f"info: {name} 本机含模板外字段 {extra}（schema 允许）")
    try:
        config.read_health_config(root)
    except config.ConfigError as exc:
        drift.append(f"drift: health.json {exc}")
    except (OSError, ValueError) as exc:
        drift.append(f"drift: health.json 不可读：{exc}")
    return drift, info


def diff_export(local: dict, other: dict) -> list[str]:
    """两份脱敏导出的差异行（§A3 二级）：local=本机，other=对端导出。

    profiles 逐字段明文对比；bindings 对形状（字段集 + host_scope）；
    keys/secrets 对指纹（id/ref 对账，digest 变化=轮换）。"""
    lines: list[str] = []
    lp, op = local.get("profiles", {}), other.get("profiles", {})
    for pid in sorted(set(lp) - set(op)):
        lines.append(f"profiles: 新增 {pid}")
    for pid in sorted(set(op) - set(lp)):
        lines.append(f"profiles: 移除 {pid}")
    for pid in sorted(set(lp) & set(op)):
        a, b = lp[pid], op[pid]
        if a != b and isinstance(a, dict) and isinstance(b, dict):
            changed = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
            lines.append(f"profiles: {pid} 变更（{','.join(changed)}）")
        elif a != b:
            lines.append(f"profiles: {pid} 变更（形态）")
    lb, ob = local.get("bindings", {}), other.get("bindings", {})
    for pid in sorted(set(lb) - set(ob)):
        lines.append(f"bindings: 新增 {pid}")
    for pid in sorted(set(ob) - set(lb)):
        lines.append(f"bindings: 移除 {pid}")
    for pid in sorted(set(lb) & set(ob)):
        a, b = lb[pid], ob[pid]
        if a == b or not isinstance(a, dict) or not isinstance(b, dict):
            if a != b:
                lines.append(f"bindings: {pid} 形状变更（形态）")
            continue
        af, bf = set(a.get("fields") or []), set(b.get("fields") or [])
        detail = []
        if af - bf:
            detail.append("+" + ",".join(sorted(af - bf)))
        if bf - af:
            detail.append("-" + ",".join(sorted(bf - af)))
        if a.get("host_scope") != b.get("host_scope"):
            detail.append("host_scope")
        if detail:
            lines.append(f"bindings: {pid} 形状变更（{'；'.join(detail)}）")
    lk = {k.get("id"): k for k in local.get("keys", []) if isinstance(k, dict)}
    ok = {k.get("id"): k for k in other.get("keys", []) if isinstance(k, dict)}
    for kid in sorted(set(lk) - set(ok)):
        lines.append(f"keys: 新增 {kid}")
    for kid in sorted(set(ok) - set(lk)):
        lines.append(f"keys: 移除 {kid}")
    for kid in sorted(set(lk) & set(ok)):
        if lk[kid].get("digest") != ok[kid].get("digest"):
            lines.append(f"keys: {kid} 轮换（digest 变化）")
    ls, os_ = local.get("secrets", {}), other.get("secrets", {})
    for ref in sorted(set(ls) - set(os_)):
        lines.append(f"secrets: 新增 {ref}")
    for ref in sorted(set(os_) - set(ls)):
        lines.append(f"secrets: 移除 {ref}")
    for ref in sorted(set(ls) & set(os_)):
        if ls[ref] != os_[ref]:
            lines.append(f"secrets: {ref} 轮换（指纹变化）")
    return lines
