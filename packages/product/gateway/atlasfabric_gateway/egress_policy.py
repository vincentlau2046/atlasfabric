"""Phase 6 N1（0.1.75）纯出口决策引擎与 N1 未支持策略外发保护（T-27 / AC-27a–i）。

严格约束：
  - 零网络调用、零 DNS 查询、零读取桌面系统代理/PAC/注册表；
  - 严格按 phase-6.md §N1 五步唯一决策顺序求值；
  - N1 阶段尚未接通 HTTPProxy 传输（归 N2/N3）：对显式配置的非默认代理策略
    或损坏配置，受影响外部请求返回 blocked / policy_not_supported（零直连、零代理），
    本机回环/管理面/本地引擎始终直连可用。
"""
from __future__ import annotations

import hashlib
import ipaddress
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit

from . import network_config

_ENV_KEYS = (
    "ATLASFABRIC_PROXY_MODE",
    "HTTP_PROXY", "http_proxy",
    "HTTPS_PROXY", "https_proxy",
    "ALL_PROXY", "all_proxy",
    "NO_PROXY", "no_proxy",
)


@dataclass(frozen=True)
class EnvSnapshot:
    values: tuple[tuple[str, str], ...]

    def get(self, key: str) -> str | None:
        for k, v in self.values:
            if k == key:
                return v
        return None


def capture_env_snapshot(env: Mapping[str, str] | None = None) -> EnvSnapshot:
    """捕获网关启动时刻的不可变代理环境变量快照（空白值等同未设置）。"""
    src = os.environ if env is None else env
    items: list[tuple[str, str]] = []
    for k in _ENV_KEYS:
        v = src.get(k)
        if isinstance(v, str):
            stripped = v.strip()
            if stripped:
                items.append((k, stripped))
    return EnvSnapshot(values=tuple(items))


def _resolve_env_pair(env: EnvSnapshot, upper: str, lower: str) -> tuple[bool, str | None, str | None]:
    """合并大小写同名变量：同值合并；两值均设且不等 → env_conflict。"""
    vu = env.get(upper)
    vl = env.get(lower)
    if vu is not None and vl is not None:
        if vu != vl:
            return False, None, "env_conflict"
        return True, vu, None
    return True, vu if vu is not None else vl, None


@dataclass(frozen=True)
class EgressDecision:
    route: str                         # "direct" | "proxy" | "blocked"
    mode: str                          # "direct" | "environment" | "manual" | "invalid"
    mode_source: str                   # "loopback" | "cli" | "env" | "file" | "provider_override" | "default" | "invalid"
    endpoint_source: str | None        # "manual" | "env_http" | "env_https" | "env_all" | None
    proxy_uri: str | None
    bypass_reason: str | None
    reason: str
    revision: int
    effective_generation: str
    pool_key: tuple
    warnings: tuple[str, ...] = ()
    ca_bundle: str | None = None
    credential_ref: str | None = None
    proxy_id: str | None = None


def redacted_proxy_id(proxy_uri: str | None) -> str | None:
    """脱敏代理端点标识（仅非秘密 12 位哈希，绝不携带原始 URL/凭据）。"""
    if not proxy_uri:
        return None
    return "pxy-" + hashlib.sha256(proxy_uri.encode("utf-8")).hexdigest()[:12]


def _is_loopback_host(host: str) -> bool:
    """精确回环判定：localhost（含尾点）、127.0.0.0/8、::1、IPv4 映射回环（禁字符串前缀匹配）。"""
    h = host.strip()
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    low = h.lower()
    if low.endswith("."):
        low = low[:-1]
    if low == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped.is_loopback
    return False


def _parse_target(target_url: str) -> tuple[bool, str | None, str | None, int | None]:
    """规范化目标 URL → (ok, scheme, norm_host, effective_port)，零 DNS。"""
    if not isinstance(target_url, str) or not target_url.strip():
        return False, None, None, None
    try:
        parts = urlsplit(target_url.strip())
    except ValueError:
        return False, None, None, None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        return False, None, None, None
    if not parts.hostname:
        return False, None, None, None
    try:
        port = parts.port
    except ValueError:
        return False, None, None, None
    if port is None:
        port = 443 if scheme == "https" else 80
    elif not (1 <= port <= 65535):
        return False, None, None, None
    norm_host = network_config._normalize_hostname(parts.hostname)
    if norm_host is None:
        return False, None, None, None
    return True, scheme, norm_host, port


def _parse_env_no_proxy(raw: str | None) -> tuple[bool, tuple[str, ...]]:
    """解析环境 NO_PROXY（逗号分隔，去空白与空项；任一条畸形整组拒绝）。"""
    if raw is None or not raw.strip():
        return True, ()
    out: list[str] = []
    for part in raw.split(","):
        s = part.strip()
        if not s:
            continue
        ok, norm, _ = network_config.validate_no_proxy_entry(s)
        if not ok or norm is None:
            return False, ()
        out.append(norm)
    return True, tuple(out)


def _match_no_proxy(entries: tuple[str, ...], host: str, port: int) -> tuple[str | None, tuple[str, ...]]:
    """零 DNS 匹配 NO_PROXY：返回 (bypass_reason | None, warnings)。"""
    warnings: list[str] = []
    target_ip = None
    try:
        target_ip = ipaddress.ip_address(host)
    except ValueError:
        target_ip = None

    for item in entries:
        if item == "*":
            warnings.append("no_proxy_wildcard_all")
            return "no_proxy_wildcard", tuple(warnings)
        # CIDR
        if "/" in item:
            if target_ip is not None:
                net = ipaddress.ip_network(item, strict=False)
                if target_ip.version == net.version and target_ip in net:
                    return "no_proxy_cidr", tuple(warnings)
                if (isinstance(target_ip, ipaddress.IPv6Address)
                        and target_ip.ipv4_mapped is not None
                        and net.version == 4
                        and target_ip.ipv4_mapped in net):
                    return "no_proxy_cidr", tuple(warnings)
            continue
        # Bracketed IPv6 with optional :port
        if item.startswith("["):
            end = item.find("]")
            ip_str = item[1:end]
            rest = item[end + 1:]
            rule_port = int(rest[1:]) if rest.startswith(":") else None
            if target_ip is not None and target_ip.compressed == ip_str:
                if rule_port is None or rule_port == port:
                    return ("no_proxy_host_port" if rule_port is not None else "no_proxy_host"), tuple(warnings)
            continue
        # Domain or IPv4 with optional leading dot and optional :port
        leading_dot = item.startswith(".")
        body = item[1:] if leading_dot else item
        rule_port = None
        rule_host = body
        if ":" in body:
            rule_host, _, p_str = body.rpartition(":")
            rule_port = int(p_str)
        if rule_port is not None and rule_port != port:
            continue
        if leading_dot:
            # 匹配根域及点边界子域，拒绝伪后缀
            if host == rule_host or host.endswith("." + rule_host):
                return ("no_proxy_host_port" if rule_port is not None else "no_proxy_domain"), tuple(warnings)
        else:
            if host == rule_host:
                return ("no_proxy_host_port" if rule_port is not None else "no_proxy_host"), tuple(warnings)
    return None, tuple(warnings)


def _gen_token(revision: int, mode: str, proxy_uri: str | None,
               credential_ref: str | None, ca_bundle: str | None) -> str:
    h = hashlib.sha256(
        f"{revision}|{mode}|{proxy_uri or ''}|{credential_ref or ''}|{ca_bundle or ''}".encode("utf-8")
    ).hexdigest()[:16]
    return f"eg-{revision}-{h}"


def _make_decision(*, route: str, mode: str, mode_source: str,
                   endpoint_source: str | None, proxy_uri: str | None,
                   bypass_reason: str | None, reason: str, revision: int,
                   warnings: tuple[str, ...] = (),
                   ca_bundle: str | None = None,
                   credential_ref: str | None = None) -> EgressDecision:
    eff = _gen_token(revision, mode, proxy_uri, credential_ref, ca_bundle)
    pool_key = (route, proxy_uri or "", credential_ref or "", ca_bundle or "", revision)
    return EgressDecision(
        route=route,
        mode=mode,
        mode_source=mode_source,
        endpoint_source=endpoint_source,
        proxy_uri=proxy_uri,
        bypass_reason=bypass_reason,
        reason=reason,
        revision=revision,
        effective_generation=eff,
        pool_key=pool_key,
        warnings=warnings,
        ca_bundle=ca_bundle,
        credential_ref=credential_ref,
        proxy_id=redacted_proxy_id(proxy_uri) if route == "proxy" else None,
    )


def decide_egress(cfg: network_config.NetworkConfigSnapshot,
                  env: EnvSnapshot,
                  *,
                  target_url: str,
                  provider_id: str | None = None,
                  purpose: str = "inference",
                  cli_proxy_mode: str | None = None,
                  root: Path | None = None) -> EgressDecision:
    """严格按 phase-6.md §N1 五步唯一决策顺序求值（纯函数，零网络/零 DNS）。"""
    # Step 1: 目标协议与回环强制直连（即使 network.json 损坏，管理/回环仍可用）
    if purpose in ("admin", "tray", "local_engine"):
        return _make_decision(
            route="direct", mode="direct", mode_source="loopback",
            endpoint_source=None, proxy_uri=None, bypass_reason="loopback",
            reason="loopback_forced_direct", revision=cfg.revision,
        )
    ok_t, scheme, host, port = _parse_target(target_url)
    if not ok_t or scheme is None or host is None or port is None:
        return _make_decision(
            route="blocked", mode="invalid", mode_source="invalid",
            endpoint_source=None, proxy_uri=None, bypass_reason=None,
            reason="invalid_target", revision=cfg.revision,
        )
    if _is_loopback_host(host):
        return _make_decision(
            route="direct", mode="direct", mode_source="loopback",
            endpoint_source=None, proxy_uri=None, bypass_reason="loopback",
            reason="loopback_forced_direct", revision=cfg.revision,
        )

    # 文件存在但损坏/非法时，禁止静默直连（无有效代即阻止受影响外发）
    if cfg.exists and not cfg.valid:
        return _make_decision(
            route="blocked", mode="invalid", mode_source="invalid",
            endpoint_source=None, proxy_uri=None, bypass_reason=None,
            reason=cfg.error_code or "config_invalid", revision=0,
        )

    # Step 2: 全局模式优先级 CLI > ATLASFABRIC_PROXY_MODE > 文件 > default(direct)
    # 供应商显式覆盖（非 inherit）高于全局默认。
    if cli_proxy_mode is not None and str(cli_proxy_mode).strip():
        raw_cli = str(cli_proxy_mode).strip()
        if raw_cli not in network_config.VALID_GLOBAL_MODES:
            return _make_decision(
                route="blocked", mode="invalid", mode_source="cli",
                endpoint_source=None, proxy_uri=None, bypass_reason=None,
                reason="invalid_mode", revision=cfg.revision,
            )
        global_mode = raw_cli
        mode_source = "cli"
    else:
        env_mode = env.get("ATLASFABRIC_PROXY_MODE")
        if env_mode is not None:
            if env_mode not in network_config.VALID_GLOBAL_MODES:
                return _make_decision(
                    route="blocked", mode="invalid", mode_source="env",
                    endpoint_source=None, proxy_uri=None, bypass_reason=None,
                    reason="invalid_mode", revision=cfg.revision,
                )
            global_mode = env_mode
            mode_source = "env"
        elif cfg.exists:
            global_mode = cfg.proxy_mode
            mode_source = "file"
        else:
            global_mode = "direct"
            mode_source = "default"

    eff_mode = global_mode
    eff_source = mode_source
    prov_ov = cfg.provider_mode(provider_id)
    if prov_ov is not None and prov_ov != "inherit":
        eff_mode = prov_ov
        eff_source = "provider_override"

    # direct 立即返回，不解析无关环境变量
    if eff_mode == "direct":
        return _make_decision(
            route="direct", mode="direct", mode_source=eff_source,
            endpoint_source=None, proxy_uri=None, bypass_reason=None,
            reason="mode_direct", revision=cfg.revision,
        )

    # Step 3 + 4: 按模式解析代理端点与 NO_PROXY
    if eff_mode == "environment":
        # 协议专用变量优先，非空非法直接 blocked（不回落 ALL_PROXY）
        if scheme == "https":
            ok_p, raw_ep, err_p = _resolve_env_pair(env, "HTTPS_PROXY", "https_proxy")
            ep_src = "env_https"
        else:
            ok_p, raw_ep, err_p = _resolve_env_pair(env, "HTTP_PROXY", "http_proxy")
            ep_src = "env_http"
        if not ok_p:
            return _make_decision(
                route="blocked", mode="environment", mode_source=eff_source,
                endpoint_source=None, proxy_uri=None, bypass_reason=None,
                reason=err_p or "env_conflict", revision=cfg.revision,
            )
        if raw_ep is None:
            ok_a, raw_ep, err_a = _resolve_env_pair(env, "ALL_PROXY", "all_proxy")
            ep_src = "env_all"
            if not ok_a:
                return _make_decision(
                    route="blocked", mode="environment", mode_source=eff_source,
                    endpoint_source=None, proxy_uri=None, bypass_reason=None,
                    reason=err_a or "env_conflict", revision=cfg.revision,
                )
        ok_np_pair, raw_np, err_np = _resolve_env_pair(env, "NO_PROXY", "no_proxy")
        if not ok_np_pair:
            return _make_decision(
                route="blocked", mode="environment", mode_source=eff_source,
                endpoint_source=None, proxy_uri=None, bypass_reason=None,
                reason=err_np or "env_conflict", revision=cfg.revision,
            )
        ok_np, no_proxy_entries = _parse_env_no_proxy(raw_np)
        if not ok_np:
            return _make_decision(
                route="blocked", mode="environment", mode_source=eff_source,
                endpoint_source=None, proxy_uri=None, bypass_reason=None,
                reason="invalid_no_proxy", revision=cfg.revision,
            )
        # Step 4: 绕行判定（零 DNS）
        bypass, warns = _match_no_proxy(no_proxy_entries, host, port)
        if bypass is not None:
            return _make_decision(
                route="direct", mode="environment", mode_source=eff_source,
                endpoint_source=None, proxy_uri=None, bypass_reason=bypass,
                reason="bypass_matched", revision=cfg.revision, warnings=warns,
            )
        # Step 5: 校验环境代理 URI（environment 首版不复用 manual 凭据或 CA）
        if raw_ep is None:
            return _make_decision(
                route="blocked", mode="environment", mode_source=eff_source,
                endpoint_source=None, proxy_uri=None, bypass_reason=None,
                reason="proxy_missing", revision=cfg.revision, warnings=warns,
            )
        ok_u, norm_uri, _ = network_config.validate_proxy_uri(raw_ep)
        if not ok_u or norm_uri is None:
            return _make_decision(
                route="blocked", mode="environment", mode_source=eff_source,
                endpoint_source=ep_src, proxy_uri=None, bypass_reason=None,
                reason="invalid_proxy_uri", revision=cfg.revision, warnings=warns,
            )
        return _make_decision(
            route="proxy", mode="environment", mode_source=eff_source,
            endpoint_source=ep_src, proxy_uri=norm_uri, bypass_reason=None,
            reason="proxy_selected", revision=cfg.revision, warnings=warns,
        )

    # eff_mode == "manual"
    no_proxy_entries = cfg.no_proxy
    bypass, warns = _match_no_proxy(no_proxy_entries, host, port)
    if bypass is not None:
        return _make_decision(
            route="direct", mode="manual", mode_source=eff_source,
            endpoint_source=None, proxy_uri=None, bypass_reason=bypass,
            reason="bypass_matched", revision=cfg.revision, warnings=warns,
        )
    proxy_uri = cfg.https_proxy if scheme == "https" else cfg.http_proxy
    if not proxy_uri:
        return _make_decision(
            route="blocked", mode="manual", mode_source=eff_source,
            endpoint_source=None, proxy_uri=None, bypass_reason=None,
            reason="proxy_missing", revision=cfg.revision, warnings=warns,
        )
    if cfg.ca_bundle is not None and root is not None:
        ok_ca, _, err_ca = network_config.resolve_ca_bundle_path(root, cfg.ca_bundle)
        if not ok_ca:
            return _make_decision(
                route="blocked", mode="manual", mode_source=eff_source,
                endpoint_source="manual", proxy_uri=None, bypass_reason=None,
                reason=err_ca or "invalid_ca_bundle", revision=cfg.revision, warnings=warns,
            )
    return _make_decision(
        route="proxy", mode="manual", mode_source=eff_source,
        endpoint_source="manual", proxy_uri=proxy_uri, bypass_reason=None,
        reason="proxy_selected", revision=cfg.revision, warnings=warns,
        ca_bundle=cfg.ca_bundle, credential_ref=cfg.credential_ref,
    )


def n1_guard_decision(root: Path, env: EnvSnapshot, *,
                      target_url: str,
                      provider_id: str | None = None,
                      purpose: str = "inference",
                      cli_proxy_mode: str | None = None) -> tuple[bool, str | None, EgressDecision]:
    """AC-27i N1 外发保护：未支持代理传输前，显式非默认代理策略或损坏配置阻止外发。

    返回 (allowed, error_code_or_None, decision)：
      - 回环或默认/显式 direct 决策且配置有效 → (True, None, decision)
      - decision.route == "blocked" → (False, decision.reason, decision)
      - decision.route == "proxy" → (False, "policy_not_supported", decision)（N2 前严禁伪装生效或降级直连）
    """
    cfg = network_config.load_network_config(root)
    dec = decide_egress(
        cfg, env, target_url=target_url,
        provider_id=provider_id, purpose=purpose,
        cli_proxy_mode=cli_proxy_mode, root=root,
    )
    if dec.route == "blocked":
        return False, dec.reason, dec
    if dec.route == "proxy":
        return False, "policy_not_supported", dec
    return True, None, dec


def n2_guard_decision(root: Path, env: EnvSnapshot, *,
                      target_url: str,
                      provider_id: str | None = None,
                      purpose: str = "inference",
                      cli_proxy_mode: str | None = None) -> tuple[bool, str | None, EgressDecision]:
    """Phase 6 N2（AC-28e）出口决策与最低保护：
      - 推理（直路/池路）启用全局代理（direct / manual / environment 全部生效）；
      - 供应商独立覆盖（与全局模式不同）归 N3，N2 显式拒绝且绝不降级为全局策略；
      - 尚未迁移的远端辅助入口（cloud_discover / cloud_probe / oauth / quota）
        在代理生效时显式阻止（零直连、不污染模型冷却，N3 逐项接通）。
    """
    cfg = network_config.load_network_config(root)
    dec = decide_egress(
        cfg, env, target_url=target_url,
        provider_id=provider_id, purpose=purpose,
        cli_proxy_mode=cli_proxy_mode, root=root,
    )
    if dec.route == "blocked":
        return False, dec.reason, dec
    if dec.mode_source == "provider_override":
        global_dec = decide_egress(
            cfg, env, target_url=target_url,
            provider_id=None, purpose=purpose,
            cli_proxy_mode=cli_proxy_mode, root=root,
        )
        if dec.mode != global_dec.mode:
            return False, "provider_override_not_supported_in_n2", dec
    if purpose in ("cloud_probe", "cloud_discover", "oauth", "quota") and dec.route == "proxy":
        return False, "egress_auxiliary_not_migrated_in_n2", dec
    return True, None, dec


def n3_guard_decision(root: Path, env: EnvSnapshot, *,
                      target_url: str,
                      provider_id: str | None = None,
                      purpose: str = "inference",
                      cli_proxy_mode: str | None = None,
                      cfg: network_config.NetworkConfigSnapshot | None = None) -> tuple[bool, str | None, EgressDecision]:
    """Phase 6 N3（T-29 / AC-29）全声明范围出口决策：
      - 支持全局代理与按供应商显式覆盖（direct / environment / manual / inherit）；
      - 覆盖推理、cloud_probe、cloud_discover、oauth、quota 全声明范围；
      - 允许调用方传入固定配置代 cfg（同请求池多候选共享同一配置代快照）；
      - 策略或配置阻塞仍 fail-closed（零隐式直连）。
    """
    snap = cfg if cfg is not None else network_config.load_network_config(root)
    dec = decide_egress(
        snap, env, target_url=target_url,
        provider_id=provider_id, purpose=purpose,
        cli_proxy_mode=cli_proxy_mode, root=root,
    )
    if dec.route == "blocked":
        return False, dec.reason, dec
    return True, None, dec


def network_diagnostics_summary(root: Path, env: EnvSnapshot, *,
                                cli_proxy_mode: str | None = None) -> dict:
    """N3 只读内部诊断摘要（含全局/供应商覆盖与辅助入口迁移状态）。"""
    cfg = network_config.load_network_config(root)
    eff_mode = cli_proxy_mode or env.get("ATLASFABRIC_PROXY_MODE") or cfg.proxy_mode
    return {
        "egress_stage": "n3_full_egress",
        "proxy_transport_enabled": bool(cfg.valid and (
            eff_mode in ("manual", "environment")
            or any(v in ("manual", "environment") for _, v in cfg.providers)
        )),
        "provider_overrides_enabled": True,
        "auxiliary_migrated": True,
        "config_exists": cfg.exists,
        "config_valid": cfg.valid,
        "revision": cfg.revision,
        "saved_mode": cfg.proxy_mode,
        "cli_proxy_mode": cli_proxy_mode,
        "env_proxy_mode": env.get("ATLASFABRIC_PROXY_MODE"),
        "error_code": cfg.error_code,
    }
