"""Phase 6 N4 (0.1.78 / T-30) 企业代理管理面：GET/PUT /admin/network、
POST /admin/network/preview、POST /admin/network/test。

安全与一致性硬边界（phase-6.md §N4 / AC-30a–d）：
  - 全读/写/预览/测试接口均受 _guard_local 保护且强制 Cache-Control: no-store；
  - 绝不回显代理凭据明文；读面仅暴露 credential_set 与不可反查的 credential_id；
  - PUT 严格锁内 CAS（expected_revision），显式 credential_action=keep|replace|clear，
    拒绝任何脱敏占位符回写为凭据；先暂存新凭据 → 全量校验 → 原子落盘 network.json →
    清理旧孤儿凭据槽；任一步骤失败回收暂存凭据、旧代零变更；
  - preview 严格零网络、零状态写、仅接受已登记 provider_id（拒绝自由 URL）；
  - test 仅消费已保存配置（校验 expected_revision，过期 409），须用户显式 confirmed=true，
    限时限频，仅测连接阶段（直连 DNS/TCP/TLS 或代理可达+适用 CONNECT/目标 TLS），
    绝不发模型推理请求，HTTP 正向代理仅连通代理时标 model_reachability="skipped"。
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets
import socket
import ssl
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import cloud as cloud_mod
from . import config as config_mod
from . import egress_policy
from . import network_config

_PLACEHOLDER_PATTERNS = frozenset({
    "***", "****", "*****", "******", "********",
    "[redacted]", "redacted", "••••••••", "••••", "••••••",
    "<redacted>", "changeme",
})

_TEST_RATE_LOCK = threading.Lock()
_TEST_TIMESTAMPS: dict[str, list[float]] = {}
_TEST_BURST_LIMIT = 20
_TEST_WINDOW_S = 60.0
_CA_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\.(?:pem|crt)$")


def _redacted_cred_id(ref: str | None) -> str | None:
    if not ref:
        return None
    return "cred-" + hashlib.sha256(ref.encode("utf-8")).hexdigest()[:12]


def _redact_uri(uri: str | None) -> str | None:
    """脱敏代理 URI（仅保留 scheme://host:port，剥除任何潜在 userinfo/query/fragment）。"""
    if not uri:
        return None
    try:
        u = urlsplit(uri)
        if not u.scheme or not u.hostname:
            return "[invalid]"
        host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
        port = f":{u.port}" if u.port is not None else ""
        return f"{u.scheme.lower()}://{host}{port}"
    except Exception:
        return "[invalid]"


def _available_ca_bundles(root: Path) -> list[str]:
    certs_dir = Path(root) / "certs"
    if not certs_dir.exists() or not certs_dir.is_dir():
        return []
    out: list[str] = []
    try:
        for p in sorted(certs_dir.iterdir()):
            if p.is_symlink() or not p.is_file():
                continue
            ok, _, _ = network_config.resolve_ca_bundle_path(root, p.name)
            if ok:
                out.append(p.name)
    except OSError:
        return []
    return out


def _registered_providers(root: Path) -> dict[str, dict[str, str]]:
    """枚举本机已登记外部 provider/profile（仅供 preview/test 按 provider_id 服务端派生目标）。"""
    out: dict[str, dict[str, str]] = {}
    try:
        cprovs = cloud_mod.read_cloud(root).get("providers") or {}
        for name, rec in cprovs.items():
            if not isinstance(rec, dict):
                continue
            urls: dict[str, str] = {}
            if isinstance(rec.get("openai_base"), str) and rec["openai_base"]:
                urls["openai"] = rec["openai_base"]
            if isinstance(rec.get("anthropic_base"), str) and rec["anthropic_base"]:
                urls["anthropic"] = rec["anthropic_base"]
            if urls:
                out[name] = urls
    except Exception:
        pass
    try:
        ups = config_mod.read_effective_upstreams(root).get("upstreams") or {}
        for pid, spec in ups.items():
            if pid in out or not isinstance(spec, dict):
                continue
            urls = {}
            if isinstance(spec.get("openai_base_url"), str) and spec["openai_base_url"]:
                urls["openai"] = spec["openai_base_url"]
            if isinstance(spec.get("anthropic_base_url"), str) and spec["anthropic_base_url"]:
                urls["anthropic"] = spec["anthropic_base_url"]
            if urls:
                out[pid] = urls
    except Exception:
        pass
    return out


def build_network_view(root: Path, env: egress_policy.EnvSnapshot, *,
                       cli_proxy_mode: str | None = None) -> dict[str, Any]:
    """GET /admin/network 只读脱敏视图（严格区分已保存值与运行实例快照）。"""
    cfg = network_config.load_network_config(root)
    cli_m = cli_proxy_mode.strip() if isinstance(cli_proxy_mode, str) and cli_proxy_mode.strip() else None
    env_m = env.get("ATLASFABRIC_PROXY_MODE")
    if cli_m is not None:
        eff_mode, eff_source = cli_m, "cli"
    elif env_m is not None:
        eff_mode, eff_source = env_m, "env"
    elif cfg.exists:
        eff_mode, eff_source = cfg.proxy_mode, "file"
    else:
        eff_mode, eff_source = "direct", "default"

    overridden_by = None
    if cli_m is not None and cli_m != cfg.proxy_mode:
        overridden_by = "cli"
    elif cli_m is None and env_m is not None and env_m != cfg.proxy_mode:
        overridden_by = "env"

    # 运行实例启动快照的环境摘要（绝不输出凭据/原始 userinfo）
    env_snapshot_summary = {
        "proxy_mode": env_m,
        "http_proxy": _redact_uri(env.get("HTTP_PROXY") or env.get("http_proxy")),
        "https_proxy": _redact_uri(env.get("HTTPS_PROXY") or env.get("https_proxy")),
        "all_proxy": _redact_uri(env.get("ALL_PROXY") or env.get("all_proxy")),
        "no_proxy_set": bool(env.get("NO_PROXY") or env.get("no_proxy")),
        "wildcard_bypass": (env.get("NO_PROXY") or env.get("no_proxy") or "").strip() == "*",
    }
    cred_set = bool(
        cfg.credential_ref and config_mod.read_secret(root, cfg.credential_ref)
    )
    warnings: list[str] = []
    if "*" in cfg.no_proxy:
        warnings.append("wildcard_bypass_all")
    if env_snapshot_summary["wildcard_bypass"] and eff_mode == "environment":
        warnings.append("env_wildcard_bypass_all")

    providers_dict = {k: {"proxy_mode": v} for k, v in cfg.providers}
    registered = sorted(_registered_providers(root).keys())
    return {
        "schema_version": 1,
        "revision": cfg.revision,
        "config_exists": cfg.exists,
        "config_valid": cfg.valid,
        "error_code": cfg.error_code,
        "saved": {
            "mode": cfg.proxy_mode,
            "http": _redact_uri(cfg.http_proxy),
            "https": _redact_uri(cfg.https_proxy),
            "no_proxy": list(cfg.no_proxy),
            "ca_bundle": cfg.ca_bundle,
            "credential_set": cred_set,
            "credential_id": _redacted_cred_id(cfg.credential_ref) if cred_set else None,
            "providers": providers_dict,
        },
        "runtime": {
            "egress_stage": "n4_managed_egress",
            "effective_mode": eff_mode,
            "mode_source": eff_source,
            "overridden_by": overridden_by,
            "cli_proxy_mode": cli_m,
            "env_snapshot": env_snapshot_summary,
            "restart_required": bool(overridden_by is not None),
            "scope_note": "覆盖推理直路/池路与云端探测/发现/OAuth/额度；npm、升级制品与引擎下载由独立通道管理。",
        },
        "available_ca_bundles": _available_ca_bundles(root),
        "registered_providers": registered,
        "warnings": warnings,
    }


def _is_placeholder_secret(val: str) -> bool:
    low = val.strip().lower()
    if not low or low in _PLACEHOLDER_PATTERNS:
        return True
    if set(low) <= {"*", "•", "·", "x"}:
        return True
    return False


def _save_ca_upload(root: Path, upload: Any) -> tuple[bool, str | None, str | None]:
    """受控 PEM CA 上传（仅写入 <root>/certs/<basename>，禁路径穿越与非 PEM）。"""
    if not isinstance(upload, dict):
        return False, None, "ca_upload 须为对象"
    fname = upload.get("filename")
    pem = upload.get("pem")
    if not isinstance(fname, str) or not _CA_NAME_RE.fullmatch(fname):
        return False, None, "ca_upload.filename 非法（仅允许安全文件名 .pem/.crt）"
    if not isinstance(pem, str) or "-----BEGIN CERTIFICATE-----" not in pem or "-----END CERTIFICATE-----" not in pem:
        return False, None, "ca_upload.pem 非有效 PEM 证书内容"
    if len(pem.encode("utf-8")) > 512 * 1024:
        return False, None, "ca_upload.pem 超过 512 KiB 上限"
    certs_dir = Path(root) / "certs"
    certs_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = certs_dir / fname
    if target.is_symlink():
        return False, None, "ca_upload 目标禁止为符号链接"
    tmp = certs_dir / f".{fname}.{secrets.token_hex(4)}.tmp"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(pem)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except Exception:
        tmp.unlink(missing_ok=True)
        return False, None, "ca_upload 写入失败"
    return True, fname, None


def handle_put_network(root: Path, env: egress_policy.EnvSnapshot,
                       payload: Any, *,
                       admin_write_lock: threading.Lock,
                       cli_proxy_mode: str | None = None) -> tuple[int, dict[str, Any]]:
    """PUT /admin/network：锁内 CAS + 凭据暂存/切换/回收 + 全量 schema 校验。"""
    if not isinstance(payload, dict):
        return 400, {"error": "invalid_json", "message": "请求体须为 JSON 对象"}
    exp_rev = payload.get("expected_revision")
    if not isinstance(exp_rev, int) or isinstance(exp_rev, bool) or exp_rev < 0:
        return 400, {"error": "expected_revision_required", "message": "必须提供非负整数 expected_revision"}

    proxy_in = payload.get("proxy")
    if proxy_in is None:
        proxy_in = {}
    if not isinstance(proxy_in, dict):
        return 400, {"error": "invalid_config", "issues": ["proxy 须为对象"]}

    providers_in = payload.get("providers")
    if providers_in is None:
        providers_in = {}
    if not isinstance(providers_in, dict):
        return 400, {"error": "invalid_config", "issues": ["providers 须为对象"]}

    cred_action = payload.get("credential_action", "keep")
    if cred_action not in ("keep", "replace", "clear"):
        return 400, {"error": "invalid_credential_action",
                     "message": "credential_action 仅允许 keep / replace / clear"}

    # 拒绝在 proxy 对象内直塞明文密码或用占位符回写凭据
    if "credential" in proxy_in or "password" in proxy_in:
        return 400, {"error": "invalid_config",
                     "issues": ["凭据须经顶层 credential_action=replace 提交，禁止写入 proxy 明文字段"]}

    # 解析新凭据（先校验再暂存）
    new_cred_raw: str | None = None
    if cred_action == "replace":
        user = payload.get("credential_username")
        pw = payload.get("credential_password")
        raw_pair = payload.get("credential")
        if isinstance(user, str) and isinstance(pw, str):
            if _is_placeholder_secret(user) or _is_placeholder_secret(pw):
                return 400, {"error": "placeholder_secret_rejected",
                             "message": "禁止将脱敏占位符回写为代理凭据"}
            if ":" in user or "\r" in user or "\n" in user or "\r" in pw or "\n" in pw:
                return 400, {"error": "invalid_credential",
                             "message": "代理用户名/密码含非法字符"}
            new_cred_raw = f"{user}:{pw}"
        elif isinstance(raw_pair, str):
            if _is_placeholder_secret(raw_pair) or ":" not in raw_pair:
                return 400, {"error": "invalid_credential",
                             "message": "credential 须为非占位符 user:password"}
            u_part, _, p_part = raw_pair.partition(":")
            if _is_placeholder_secret(u_part) or _is_placeholder_secret(p_part) \
                    or "\r" in raw_pair or "\n" in raw_pair:
                return 400, {"error": "placeholder_secret_rejected",
                             "message": "禁止将脱敏占位符或非法字符写入代理凭据"}
            new_cred_raw = raw_pair
        else:
            return 400, {"error": "credential_required",
                         "message": "credential_action=replace 时须提供新凭据"}

    # 独立 * 绕行须显式确认（phase-6.md §N1 #4）
    no_proxy_raw = proxy_in.get("no_proxy") or []
    if isinstance(no_proxy_raw, list) and any(isinstance(x, str) and x.strip() == "*" for x in no_proxy_raw):
        if payload.get("confirm_wildcard_bypass") is not True:
            return 400, {"error": "wildcard_bypass_confirmation_required",
                         "message": "独立 * 将绕行所有目标，保存前须传 confirm_wildcard_bypass=true 确认"}

    # 可选受控 CA 上传（不接受任意本机路径）
    ca_bundle_name = proxy_in.get("ca_bundle")
    if payload.get("ca_upload") is not None:
        ok_ca, saved_name, ca_err = _save_ca_upload(root, payload["ca_upload"])
        if not ok_ca:
            return 400, {"error": "invalid_ca_bundle", "message": ca_err}
        ca_bundle_name = saved_name

    staged_ref: str | None = None
    old_ref_to_cleanup: str | None = None

    with admin_write_lock:
        cur_cfg = network_config.load_network_config(root)
        if cur_cfg.revision != exp_rev:
            return 409, {
                "error": "revision_conflict",
                "current_revision": cur_cfg.revision,
                "current": build_network_view(root, env, cli_proxy_mode=cli_proxy_mode),
            }

        # 确定最终 credential_ref（暂存新凭据槽位，失败必清理）
        if cred_action == "keep":
            final_cred_ref = cur_cfg.credential_ref
        elif cred_action == "clear":
            final_cred_ref = None
            old_ref_to_cleanup = cur_cfg.credential_ref
        else:
            staged_ref = f"proxies/cred-{secrets.token_hex(6)}"
            config_mod.write_secret(root, staged_ref, new_cred_raw or "")
            final_cred_ref = staged_ref
            if cur_cfg.credential_ref and cur_cfg.credential_ref != staged_ref:
                old_ref_to_cleanup = cur_cfg.credential_ref

        # 组装纯净候选对象（不含明文凭据）
        cand_proxy: dict[str, Any] = {
            "mode": proxy_in.get("mode", "direct"),
        }
        if proxy_in.get("http"):
            cand_proxy["http"] = proxy_in["http"]
        if proxy_in.get("https"):
            cand_proxy["https"] = proxy_in["https"]
        if no_proxy_raw:
            cand_proxy["no_proxy"] = no_proxy_raw
        if ca_bundle_name:
            cand_proxy["ca_bundle"] = ca_bundle_name
        if final_cred_ref:
            cand_proxy["credential_ref"] = final_cred_ref

        cand_body = {
            "proxy": cand_proxy,
            "providers": providers_in,
        }
        # 全量校验（含单端点凭据绑定、URI、CIDR、PEM CA 文件核验）
        try:
            network_config.validate_network_payload(cand_body)
        except network_config.NetworkConfigError as exc:
            if staged_ref:
                _delete_secret_quietly(root, staged_ref)
            return 400, {"error": "invalid_config", "issues": list(exc.issues)}
        if ca_bundle_name is not None:
            ok_ca_f, _, err_ca_f = network_config.resolve_ca_bundle_path(root, ca_bundle_name)
            if not ok_ca_f:
                if staged_ref:
                    _delete_secret_quietly(root, staged_ref)
                return 400, {"error": "invalid_ca_bundle", "issues": [err_ca_f or "invalid_ca_bundle"]}

        try:
            network_config.write_network_config(
                root, cand_body, expected_revision=exp_rev)
        except config_mod.RevisionConflict as exc:
            if staged_ref:
                _delete_secret_quietly(root, staged_ref)
            return 409, {
                "error": "revision_conflict",
                "current_revision": exc.current_revision,
                "current": build_network_view(root, env, cli_proxy_mode=cli_proxy_mode),
            }
        except ValueError as exc:
            if staged_ref:
                _delete_secret_quietly(root, staged_ref)
            return 400, {"error": "invalid_config", "issues": [str(exc)]}

        # 新代已原子提交：清理旧的无引用代理凭据槽（仅清理 proxies/* 命名空间）
        if old_ref_to_cleanup and old_ref_to_cleanup.startswith("proxies/"):
            _delete_secret_quietly(root, old_ref_to_cleanup)

    return 200, build_network_view(root, env, cli_proxy_mode=cli_proxy_mode)


def _delete_secret_quietly(root: Path, ref: str) -> None:
    try:
        p = Path(root) / "secrets" / ref
        if p.exists() and p.is_file() and not p.is_symlink():
            p.unlink(missing_ok=True)
    except OSError:
        pass


def handle_preview_network(root: Path, env: egress_policy.EnvSnapshot,
                           payload: Any, *,
                           cli_proxy_mode: str | None = None) -> tuple[int, dict[str, Any]]:
    """POST /admin/network/preview：零网络、零状态写，按本机已登记 provider_id 预览出口决策。"""
    if not isinstance(payload, dict):
        return 400, {"error": "invalid_json"}
    # 拒绝自由 URL（仅允许本机已登记 provider_id）
    if "url" in payload or "target_url" in payload:
        return 400, {"error": "free_url_not_allowed",
                     "message": "预览仅接受本机已登记 provider_id，禁止提交自由 URL"}
    provider_id = payload.get("provider_id")
    if not isinstance(provider_id, str) or not provider_id.strip():
        return 400, {"error": "provider_id_required"}
    provider_id = provider_id.strip()
    reg = _registered_providers(root)
    urls = reg.get(provider_id)
    if not urls:
        return 404, {"error": "unknown_provider", "provider_id": provider_id}

    protocol = payload.get("protocol") or ("openai" if "openai" in urls else "anthropic")
    if protocol not in ("openai", "anthropic") or protocol not in urls:
        protocol = next(iter(urls))
    target_url = urls[protocol]

    # 可选受限候选配置（仅内存求值，零写盘）
    cur_cfg = network_config.load_network_config(root)
    if payload.get("candidate") is not None:
        cand = payload["candidate"]
        if not isinstance(cand, dict):
            return 400, {"error": "invalid_candidate"}
        cand_proxy = dict(cand.get("proxy") or {})
        if cur_cfg.credential_ref and "credential_ref" not in cand_proxy:
            cand_proxy["credential_ref"] = cur_cfg.credential_ref
        eval_dict = {
            "schema_version": 1,
            "revision": cur_cfg.revision,
            "proxy": cand_proxy,
            "providers": cand.get("providers") if isinstance(cand.get("providers"), dict) else {},
        }
        snap = network_config.parse_network_config_dict(eval_dict, exists=True, root=root)
        if not snap.valid:
            return 400, {"error": "invalid_candidate", "issues": list(snap.issues)}
    else:
        snap = cur_cfg

    dec = egress_policy.decide_egress(
        snap, env, target_url=target_url,
        provider_id=provider_id, purpose="inference",
        cli_proxy_mode=cli_proxy_mode, root=root,
    )
    u = urlsplit(target_url)
    return 200, {
        "provider_id": provider_id,
        "protocol": protocol,
        "target_scheme": (u.scheme or "").lower(),
        "route": dec.route,
        "mode": dec.mode,
        "mode_source": dec.mode_source,
        "endpoint_source": dec.endpoint_source,
        "bypass_reason": dec.bypass_reason,
        "reason": dec.reason,
        "proxy_id": dec.proxy_id,
        "proxy_endpoint": _redact_uri(dec.proxy_uri),
        "revision": dec.revision,
        "effective_generation": dec.effective_generation,
        "warnings": list(dec.warnings),
        "side_effects": False,
    }


def _check_test_rate_limit(root_key: str) -> bool:
    now = time.monotonic()
    with _TEST_RATE_LOCK:
        stamps = [t for t in _TEST_TIMESTAMPS.get(root_key, []) if now - t < _TEST_WINDOW_S]
        if len(stamps) >= _TEST_BURST_LIMIT:
            _TEST_TIMESTAMPS[root_key] = stamps
            return False
        stamps.append(now)
        _TEST_TIMESTAMPS[root_key] = stamps
        return True


def handle_test_network(root: Path, env: egress_policy.EnvSnapshot,
                        payload: Any, *,
                        cli_proxy_mode: str | None = None,
                        timeout_s: float = 5.0) -> tuple[int, dict[str, Any]]:
    """POST /admin/network/test：受控连接阶段诊断（零模型生成、已保存配置 CAS 校验）。"""
    if not isinstance(payload, dict):
        return 400, {"error": "invalid_json"}
    if "url" in payload or "target_url" in payload:
        return 400, {"error": "free_url_not_allowed",
                     "message": "连接测试仅接受已保存 provider_id，禁止自由 URL"}
    if payload.get("confirmed") is not True:
        return 400, {"error": "confirmation_required",
                     "message": "主动连接测试须用户显式确认（confirmed=true）"}
    exp_rev = payload.get("expected_revision")
    if not isinstance(exp_rev, int) or isinstance(exp_rev, bool) or exp_rev < 0:
        return 400, {"error": "expected_revision_required"}
    provider_id = payload.get("provider_id")
    if not isinstance(provider_id, str) or not provider_id.strip():
        return 400, {"error": "provider_id_required"}
    provider_id = provider_id.strip()

    if not _check_test_rate_limit(str(Path(root).resolve())):
        return 429, {"error": "rate_limited", "message": "连接测试过于频繁，请稍后重试"}

    cfg = network_config.load_network_config(root)
    if cfg.revision != exp_rev:
        return 409, {"error": "revision_conflict", "current_revision": cfg.revision}

    reg = _registered_providers(root)
    urls = reg.get(provider_id)
    if not urls:
        return 404, {"error": "unknown_provider", "provider_id": provider_id}
    protocol = payload.get("protocol") or ("openai" if "openai" in urls else "anthropic")
    if protocol not in ("openai", "anthropic") or protocol not in urls:
        protocol = next(iter(urls))
    target_url = urls[protocol]

    dec = egress_policy.decide_egress(
        cfg, env, target_url=target_url,
        provider_id=provider_id, purpose="inference",
        cli_proxy_mode=cli_proxy_mode, root=root,
    )
    t0 = time.monotonic()
    u = urlsplit(target_url)
    scheme = (u.scheme or "").lower()
    host = u.hostname or ""
    port = u.port or (443 if scheme == "https" else 80)
    bounded = max(0.5, min(float(timeout_s), 5.0))

    if dec.route == "blocked":
        return 200, {
            "ok": False,
            "provider_id": provider_id,
            "route": "blocked",
            "stage": "policy",
            "reason": dec.reason,
            "revision": dec.revision,
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "stages": {"policy": "blocked", "proxy": "skipped", "tls": "skipped"},
            "model_generation_called": False,
        }

    if dec.route == "direct":
        stages = {"dns": "pending", "tcp": "skipped", "tls": "skipped"}
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            stages["dns"] = "ok"
        except OSError:
            stages["dns"] = "failed"
            return 200, {
                "ok": False, "provider_id": provider_id, "route": "direct",
                "stage": "dns", "reason": "dns_failed", "revision": dec.revision,
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "stages": stages, "model_generation_called": False,
            }
        sock = None
        try:
            sock = socket.create_connection((infos[0][4][0], port), timeout=bounded)
            stages["tcp"] = "ok"
            if scheme == "https":
                ctx = ssl.create_default_context()
                tls_sock = ctx.wrap_socket(sock, server_hostname=host)
                tls_sock.close()
                sock = None
                stages["tls"] = "ok"
            return 200, {
                "ok": True, "provider_id": provider_id, "route": "direct",
                "stage": "tls" if scheme == "https" else "tcp",
                "reason": "ok", "revision": dec.revision,
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "stages": stages, "model_generation_called": False,
            }
        except ssl.SSLError:
            stages["tls"] = "failed"
            return 200, {
                "ok": False, "provider_id": provider_id, "route": "direct",
                "stage": "target_tls", "reason": "target_tls", "revision": dec.revision,
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "stages": stages, "model_generation_called": False,
            }
        except OSError:
            stages["tcp"] = "failed"
            return 200, {
                "ok": False, "provider_id": provider_id, "route": "direct",
                "stage": "tcp", "reason": "connect_failed", "revision": dec.revision,
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "stages": stages, "model_generation_called": False,
            }
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    # dec.route == "proxy"
    pu = urlsplit(dec.proxy_uri or "")
    p_host = pu.hostname or ""
    p_port = pu.port or 80
    stages = {
        "proxy_tcp": "pending",
        "proxy_connect": "skipped",
        "target_dns": "delegated",
        "target_tls": "skipped",
        "model_reachability": "skipped",
    }
    # 加载可选代理认证与自定义 CA（仅校验，绝不外泄）
    auth_hdr = ""
    if dec.credential_ref:
        raw_cred = config_mod.read_secret(root, dec.credential_ref)
        if not raw_cred or ":" not in raw_cred:
            return 200, {
                "ok": False, "provider_id": provider_id, "route": "proxy",
                "proxy_id": dec.proxy_id, "stage": "policy",
                "reason": "invalid_proxy_credential", "revision": dec.revision,
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "stages": stages, "model_generation_called": False,
            }
        b64 = base64.b64encode(raw_cred.encode("utf-8")).decode("ascii")
        auth_hdr = f"Proxy-Authorization: Basic {b64}\r\n"

    ssl_ctx = None
    if scheme == "https":
        ssl_ctx = ssl.create_default_context()
        if dec.ca_bundle:
            ok_ca, ca_path, err_ca = network_config.resolve_ca_bundle_path(root, dec.ca_bundle)
            if not ok_ca or ca_path is None:
                return 200, {
                    "ok": False, "provider_id": provider_id, "route": "proxy",
                    "proxy_id": dec.proxy_id, "stage": "policy",
                    "reason": err_ca or "invalid_ca_bundle", "revision": dec.revision,
                    "duration_ms": int((time.monotonic() - t0) * 1000),
                    "stages": stages, "model_generation_called": False,
                }
            ssl_ctx.load_verify_locations(cafile=str(ca_path))

    sock = None
    try:
        sock = socket.create_connection((p_host, p_port), timeout=bounded)
        stages["proxy_tcp"] = "ok"
        if scheme == "http":
            # HTTP 正向代理：仅验证代理可达，禁止声称模型已可用
            return 200, {
                "ok": True, "provider_id": provider_id, "route": "proxy",
                "proxy_id": dec.proxy_id, "stage": "proxy_tcp",
                "reason": "proxy_reachable_only", "revision": dec.revision,
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "stages": stages, "model_generation_called": False,
            }
        # HTTPS CONNECT + 目标 TLS 握手（零 HTTP/模型请求）
        req_wire = (
            f"CONNECT {host}:{port} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"{auth_hdr}"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        sock.sendall(req_wire)
        resp_buf = b""
        while b"\r\n\r\n" not in resp_buf and len(resp_buf) < 8192:
            chunk = sock.recv(4096)
            if not chunk:
                break
            resp_buf += chunk
        status_line = resp_buf.split(b"\r\n", 1)[0].decode("iso-8859-1", "replace")
        m_st = re.match(r"^HTTP/\d\.\d\s+(\d{3})\b", status_line)
        c_code = int(m_st.group(1)) if m_st else None
        if c_code is None or not (200 <= c_code < 300):
            stages["proxy_connect"] = "failed"
            reason = ("proxy_auth" if c_code == 407
                      else "proxy_denied" if c_code == 403
                      else "proxy_handshake")
            return 200, {
                "ok": False, "provider_id": provider_id, "route": "proxy",
                "proxy_id": dec.proxy_id, "stage": reason,
                "reason": reason, "revision": dec.revision,
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "stages": stages, "model_generation_called": False,
            }
        stages["proxy_connect"] = "ok"
        try:
            tls_sock = ssl_ctx.wrap_socket(sock, server_hostname=host)
            tls_sock.close()
            sock = None
            stages["target_tls"] = "ok"
        except ssl.SSLError:
            stages["target_tls"] = "failed"
            return 200, {
                "ok": False, "provider_id": provider_id, "route": "proxy",
                "proxy_id": dec.proxy_id, "stage": "target_tls",
                "reason": "target_tls", "revision": dec.revision,
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "stages": stages, "model_generation_called": False,
            }
        return 200, {
            "ok": True, "provider_id": provider_id, "route": "proxy",
            "proxy_id": dec.proxy_id, "stage": "target_tls",
            "reason": "ok", "revision": dec.revision,
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "stages": stages, "model_generation_called": False,
        }
    except OSError:
        stages["proxy_tcp"] = "failed"
        return 200, {
            "ok": False, "provider_id": provider_id, "route": "proxy",
            "proxy_id": dec.proxy_id, "stage": "proxy_connect",
            "reason": "proxy_connect", "revision": dec.revision,
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "stages": stages, "model_generation_called": False,
        }
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
