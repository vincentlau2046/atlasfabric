"""Phase 6 N1（0.1.75）企业网络与代理配置单写者（`<root>/network.json`）。

schema v1：
  {
    "schema_version": 1,
    "revision": 0,
    "proxy": {
      "mode": "direct" | "environment" | "manual",
      "http": "http://host:port" | null,
      "https": "http://host:port" | null,
      "no_proxy": ["..."],
      "credential_ref": "proxies/<id>" | null,
      "ca_bundle": "<name>.pem" | null
    },
    "providers": {
      "<provider_id>": {"proxy_mode": "inherit" | "direct" | "environment" | "manual"}
    }
  }

不变量：
  - 缺文件 = valid 默认代（revision=0, mode="direct", providers={}）；
  - 文件存在但损坏/未知字段/版本越界/规则校验失败 = invalid 快照（绝不静默降级为 direct）；
  - 首版代理 URI 仅允许 http://host:port（1–65535），拒 userinfo、query、fragment、非根路径；
  - 单一 credential_ref 至多绑定一个规范化代理端点（http/https 不同端点共用同一引用即拒）；
  - ca_bundle 限定在 `<root>/certs/` 内，拒穿越/符号链接/非 PEM 内容。
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import config

SCHEMA_VERSION = 1
VALID_GLOBAL_MODES = frozenset({"direct", "environment", "manual"})
VALID_PROVIDER_MODES = frozenset({"inherit", "direct", "environment", "manual"})
_ALLOWED_TOP_KEYS = frozenset({"schema_version", "revision", "proxy", "providers"})
_ALLOWED_PROXY_KEYS = frozenset({"mode", "http", "https", "no_proxy", "credential_ref", "ca_bundle"})
_ALLOWED_PROVIDER_KEYS = frozenset({"proxy_mode"})
_CRED_REF_RE = re.compile(r"^proxies/[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_CA_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class NetworkConfigError(ValueError):
    def __init__(self, issues: list[str], code: str = "invalid_network_config"):
        self.issues = list(issues)
        self.code = code
        super().__init__("; ".join(issues))


@dataclass(frozen=True)
class NetworkConfigSnapshot:
    valid: bool
    exists: bool
    revision: int
    proxy_mode: str
    http_proxy: str | None
    https_proxy: str | None
    no_proxy: tuple[str, ...]
    credential_ref: str | None
    ca_bundle: str | None
    providers: tuple[tuple[str, str], ...]
    error_code: str | None = None
    issues: tuple[str, ...] = ()

    def provider_mode(self, provider_id: str | None) -> str | None:
        if not provider_id:
            return None
        for pid, mode in self.providers:
            if pid == provider_id:
                return mode
        return None


def _normalize_hostname(host: str) -> str | None:
    if not isinstance(host, str):
        return None
    raw = host.strip()
    if not raw or any(ch.isspace() or ord(ch) < 32 for ch in raw):
        return None
    # IPv6 literal (with or without brackets)
    bare = raw[1:-1] if raw.startswith("[") and raw.endswith("]") else raw
    try:
        ip = ipaddress.ip_address(bare)
        return ip.compressed
    except ValueError:
        pass
    # Strip single trailing dot (FQDN)
    if raw.endswith("."):
        raw = raw[:-1]
    if not raw or raw.endswith(".") or raw.startswith(".") or ".." in raw:
        return None
    try:
        ascii_host = raw.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return None
    if not ascii_host or len(ascii_host) > 253:
        return None
    for label in ascii_host.split("."):
        if not label or len(label) > 63:
            return None
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label):
            return None
    return ascii_host


def validate_proxy_uri(raw: Any) -> tuple[bool, str | None, str | None]:
    """校验首版代理 URI：仅允许 http://host:port（1–65535），拒 userinfo/query/fragment/非根路径。"""
    if not isinstance(raw, str):
        return False, None, "proxy_uri_not_string"
    s = raw.strip()
    if not s or any(ord(c) < 32 or c.isspace() for c in s):
        return False, None, "invalid_proxy_uri"
    try:
        parts = urlsplit(s)
    except ValueError:
        return False, None, "invalid_proxy_uri"
    if parts.scheme.lower() != "http":
        return False, None, "invalid_proxy_scheme"
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return False, None, "proxy_userinfo_forbidden"
    if parts.query or parts.fragment or (parts.path not in ("", "/")):
        return False, None, "invalid_proxy_path"
    if not parts.hostname:
        return False, None, "invalid_proxy_host"
    try:
        port = parts.port
    except ValueError:
        return False, None, "invalid_proxy_port"
    if port is None or not (1 <= port <= 65535):
        return False, None, "invalid_proxy_port"
    norm_host = _normalize_hostname(parts.hostname)
    if norm_host is None:
        return False, None, "invalid_proxy_host"
    if ":" in norm_host:
        norm_uri = f"http://[{norm_host}]:{port}"
    else:
        norm_uri = f"http://{norm_host}:{port}"
    return True, norm_uri, None


def validate_no_proxy_entry(raw: Any) -> tuple[bool, str | None, str | None]:
    """校验单条 NO_PROXY / no_proxy 项，拒混合通配符与畸形 CIDR/端口。"""
    if not isinstance(raw, str):
        return False, None, "no_proxy_entry_not_string"
    s = raw.strip()
    if not s or any(ord(c) < 32 or c.isspace() for c in s):
        return False, None, "invalid_no_proxy_entry"
    if s == "*":
        return True, "*", None
    if "*" in s:
        return False, None, "mixed_wildcard_forbidden"
    # CIDR literal
    if "/" in s:
        try:
            net = ipaddress.ip_network(s, strict=False)
        except ValueError:
            return False, None, "invalid_no_proxy_cidr"
        return True, str(net), None
    # Leading-dot domain (optional :port)
    leading_dot = s.startswith(".")
    body = s[1:] if leading_dot else s
    if not body:
        return False, None, "invalid_no_proxy_entry"

    host_part = body
    port_part: int | None = None
    if body.startswith("["):
        end = body.find("]")
        if end == -1:
            return False, None, "invalid_no_proxy_ipv6"
        host_part = body[1:end]
        rest = body[end + 1:]
        if rest:
            if not rest.startswith(":") or not rest[1:].isdigit():
                return False, None, "invalid_no_proxy_port"
            port_part = int(rest[1:])
            if not (1 <= port_part <= 65535):
                return False, None, "invalid_no_proxy_port"
        try:
            ip = ipaddress.ip_address(host_part)
        except ValueError:
            return False, None, "invalid_no_proxy_ipv6"
        if leading_dot:
            return False, None, "invalid_no_proxy_entry"
        norm = f"[{ip.compressed}]:{port_part}" if port_part is not None else f"[{ip.compressed}]"
        return True, norm, None

    # Check bare IPv6 without brackets
    if body.count(":") > 1:
        if leading_dot:
            return False, None, "invalid_no_proxy_entry"
        try:
            ip = ipaddress.ip_address(body)
        except ValueError:
            return False, None, "invalid_no_proxy_ipv6"
        return True, f"[{ip.compressed}]", None

    # Optional :port for domain or IPv4
    if ":" in body:
        h, _, p_str = body.rpartition(":")
        if not h or not p_str.isdigit():
            return False, None, "invalid_no_proxy_port"
        port_part = int(p_str)
        if not (1 <= port_part <= 65535):
            return False, None, "invalid_no_proxy_port"
        host_part = h

    norm_host = _normalize_hostname(host_part)
    if norm_host is None:
        return False, None, "invalid_no_proxy_host"
    if leading_dot:
        # Leading dot only valid for domain names, not IP literals
        try:
            ipaddress.ip_address(norm_host)
            return False, None, "invalid_no_proxy_leading_dot_ip"
        except ValueError:
            pass
    prefix = "." if leading_dot else ""
    if port_part is not None:
        return True, f"{prefix}{norm_host}:{port_part}", None
    return True, f"{prefix}{norm_host}", None


def validate_credential_ref(raw: Any) -> tuple[bool, str | None, str | None]:
    if raw is None:
        return True, None, None
    if not isinstance(raw, str) or not _CRED_REF_RE.fullmatch(raw) or ".." in raw:
        return False, None, "invalid_credential_ref"
    return True, raw, None


def validate_ca_bundle_name(raw: Any) -> tuple[bool, str | None, str | None]:
    if raw is None:
        return True, None, None
    if not isinstance(raw, str) or not _CA_NAME_RE.fullmatch(raw) or ".." in raw or "/" in raw or "\\" in raw:
        return False, None, "invalid_ca_bundle"
    return True, raw, None


def resolve_ca_bundle_path(root: Path, ca_bundle: str) -> tuple[bool, Path | None, str | None]:
    """核验受控 `<root>/certs/<ca_bundle>` 存在、非符号链接、常规文件且含合法 PEM 证书块。"""
    ok, name, err = validate_ca_bundle_name(ca_bundle)
    if not ok or name is None:
        return False, None, err or "invalid_ca_bundle"
    certs_dir = Path(root) / "certs"
    target = certs_dir / name
    try:
        st_dir = os.lstat(str(certs_dir))
        if stat.S_ISLNK(st_dir.st_mode) or not stat.S_ISDIR(st_dir.st_mode):
            return False, None, "invalid_ca_bundle"
        st = os.lstat(str(target))
    except OSError:
        return False, None, "ca_bundle_missing"
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return False, None, "invalid_ca_bundle"
    real_dir = os.path.realpath(str(certs_dir))
    real_target = os.path.realpath(str(target))
    if os.path.dirname(real_target) != real_dir:
        return False, None, "invalid_ca_bundle"
    if st.st_size <= 0 or st.st_size > 4 * 1024 * 1024:
        return False, None, "invalid_ca_bundle"
    try:
        content = Path(real_target).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False, None, "invalid_ca_bundle"
    if "-----BEGIN CERTIFICATE-----" not in content or "-----END CERTIFICATE-----" not in content:
        return False, None, "invalid_ca_bundle_pem"
    return True, Path(real_target), None


def validate_network_payload(raw: Any) -> dict[str, Any]:
    """严格校验 network.json 载荷，返回规范化字典；失败抛 NetworkConfigError。"""
    issues: list[str] = []
    if not isinstance(raw, dict):
        raise NetworkConfigError(["network.json root must be an object"], code="config_invalid")
    unknown_top = sorted(set(raw.keys()) - _ALLOWED_TOP_KEYS)
    if unknown_top:
        issues.append(f"unknown top-level keys: {unknown_top}")
    sv = raw.get("schema_version", SCHEMA_VERSION)
    if isinstance(sv, bool) or not isinstance(sv, int) or sv != SCHEMA_VERSION:
        issues.append(f"unsupported schema_version: {sv!r}")
    rev = raw.get("revision", 0)
    if isinstance(rev, bool) or not isinstance(rev, int) or rev < 0:
        issues.append(f"invalid revision: {rev!r}")

    proxy_raw = raw.get("proxy")
    if proxy_raw is None:
        proxy_raw = {}
    if not isinstance(proxy_raw, dict):
        issues.append("proxy must be an object")
        proxy_raw = {}
    unknown_proxy = sorted(set(proxy_raw.keys()) - _ALLOWED_PROXY_KEYS)
    if unknown_proxy:
        issues.append(f"unknown proxy keys: {unknown_proxy}")

    mode = proxy_raw.get("mode", "direct")
    if not isinstance(mode, str) or mode not in VALID_GLOBAL_MODES:
        issues.append(f"invalid proxy.mode: {mode!r}")

    norm_http: str | None = None
    if proxy_raw.get("http") is not None:
        ok, norm_http, err = validate_proxy_uri(proxy_raw.get("http"))
        if not ok:
            issues.append(f"invalid proxy.http: {err}")

    norm_https: str | None = None
    if proxy_raw.get("https") is not None:
        ok, norm_https, err = validate_proxy_uri(proxy_raw.get("https"))
        if not ok:
            issues.append(f"invalid proxy.https: {err}")

    np_raw = proxy_raw.get("no_proxy", [])
    norm_no_proxy: list[str] = []
    if not isinstance(np_raw, list):
        issues.append("proxy.no_proxy must be a list")
    else:
        for item in np_raw:
            ok, norm_item, err = validate_no_proxy_entry(item)
            if not ok or norm_item is None:
                issues.append(f"invalid proxy.no_proxy entry {item!r}: {err}")
            else:
                norm_no_proxy.append(norm_item)

    ok_cred, cred_ref, err_cred = validate_credential_ref(proxy_raw.get("credential_ref"))
    if not ok_cred:
        issues.append(f"invalid proxy.credential_ref: {err_cred}")
    if cred_ref is not None and norm_http is not None and norm_https is not None and norm_http != norm_https:
        issues.append("credential_ref_multi_endpoint_conflict: single credential_ref cannot bind to different http/https proxy endpoints")

    ok_ca, ca_bundle, err_ca = validate_ca_bundle_name(proxy_raw.get("ca_bundle"))
    if not ok_ca:
        issues.append(f"invalid proxy.ca_bundle: {err_ca}")

    provs_raw = raw.get("providers")
    if provs_raw is None:
        provs_raw = {}
    norm_provs: dict[str, dict[str, str]] = {}
    if not isinstance(provs_raw, dict):
        issues.append("providers must be an object")
    else:
        for pid, prec in provs_raw.items():
            if not isinstance(pid, str) or not pid:
                issues.append(f"invalid provider id: {pid!r}")
                continue
            if not isinstance(prec, dict):
                issues.append(f"providers.{pid} must be an object")
                continue
            unknown_p = sorted(set(prec.keys()) - _ALLOWED_PROVIDER_KEYS)
            if unknown_p:
                issues.append(f"providers.{pid} unknown keys: {unknown_p}")
                continue
            pmode = prec.get("proxy_mode", "inherit")
            if not isinstance(pmode, str) or pmode not in VALID_PROVIDER_MODES:
                issues.append(f"providers.{pid}.proxy_mode invalid: {pmode!r}")
                continue
            norm_provs[pid] = {"proxy_mode": pmode}

    if issues:
        raise NetworkConfigError(issues, code="config_invalid")

    return {
        "schema_version": SCHEMA_VERSION,
        "revision": rev,
        "proxy": {
            "mode": mode,
            "http": norm_http,
            "https": norm_https,
            "no_proxy": norm_no_proxy,
            "credential_ref": cred_ref,
            "ca_bundle": ca_bundle,
        },
        "providers": norm_provs,
    }


def parse_network_config_dict(raw: Any, *, exists: bool = True,
                              root: Path | None = None) -> NetworkConfigSnapshot:
    """将内存字典解析为不可变 NetworkConfigSnapshot（供预览与校验复用，零写盘）。"""
    try:
        norm = validate_network_payload(raw)
    except NetworkConfigError as exc:
        return NetworkConfigSnapshot(
            valid=False, exists=exists, revision=0,
            proxy_mode="invalid", http_proxy=None, https_proxy=None,
            no_proxy=(), credential_ref=None, ca_bundle=None, providers=(),
            error_code=exc.code, issues=tuple(exc.issues),
        )
    pr = norm["proxy"]
    if pr["ca_bundle"] is not None and root is not None:
        ok_ca, _, err_ca = resolve_ca_bundle_path(root, pr["ca_bundle"])
        if not ok_ca:
            return NetworkConfigSnapshot(
                valid=False, exists=exists, revision=norm["revision"],
                proxy_mode="invalid", http_proxy=None, https_proxy=None,
                no_proxy=(), credential_ref=None, ca_bundle=pr["ca_bundle"], providers=(),
                error_code=err_ca or "invalid_ca_bundle",
                issues=(err_ca or "invalid_ca_bundle",),
            )
    provs = tuple(sorted((pid, prec["proxy_mode"]) for pid, prec in norm["providers"].items()))
    return NetworkConfigSnapshot(
        valid=True, exists=exists, revision=norm["revision"],
        proxy_mode=pr["mode"], http_proxy=pr["http"], https_proxy=pr["https"],
        no_proxy=tuple(pr["no_proxy"]), credential_ref=pr["credential_ref"],
        ca_bundle=pr["ca_bundle"], providers=provs,
    )


def network_config_path(root: Path) -> Path:
    return Path(root) / "network.json"


def load_network_config(root: Path) -> NetworkConfigSnapshot:
    """只读加载 `<root>/network.json`；缺文件=有效默认直连；损坏/越界=invalid 快照（不静默降级）。"""
    path = network_config_path(root)
    if not path.exists():
        return NetworkConfigSnapshot(
            valid=True,
            exists=False,
            revision=0,
            proxy_mode="direct",
            http_proxy=None,
            https_proxy=None,
            no_proxy=(),
            credential_ref=None,
            ca_bundle=None,
            providers=(),
        )
    try:
        raw_text = path.read_text(encoding="utf-8")
        parsed = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return NetworkConfigSnapshot(
            valid=False,
            exists=True,
            revision=0,
            proxy_mode="invalid",
            http_proxy=None,
            https_proxy=None,
            no_proxy=(),
            credential_ref=None,
            ca_bundle=None,
            providers=(),
            error_code="config_invalid",
            issues=(f"read_or_parse_error:{type(exc).__name__}",),
        )
    try:
        norm = validate_network_payload(parsed)
    except NetworkConfigError as exc:
        return NetworkConfigSnapshot(
            valid=False,
            exists=True,
            revision=0,
            proxy_mode="invalid",
            http_proxy=None,
            https_proxy=None,
            no_proxy=(),
            credential_ref=None,
            ca_bundle=None,
            providers=(),
            error_code=exc.code,
            issues=tuple(exc.issues),
        )
    pr = norm["proxy"]
    provs = tuple(sorted((pid, prec["proxy_mode"]) for pid, prec in norm["providers"].items()))
    return NetworkConfigSnapshot(
        valid=True,
        exists=True,
        revision=norm["revision"],
        proxy_mode=pr["mode"],
        http_proxy=pr["http"],
        https_proxy=pr["https"],
        no_proxy=tuple(pr["no_proxy"]),
        credential_ref=pr["credential_ref"],
        ca_bundle=pr["ca_bundle"],
        providers=provs,
    )


def write_network_config(root: Path, payload: dict[str, Any], expected_revision: int) -> int:
    """CAS 原子写入 `<root>/network.json`（N4 开放管理写面复用，N1 仅保留单写原语）。"""
    cur = load_network_config(root)
    cur_rev = cur.revision if cur.valid else -1
    if cur.valid and cur_rev != expected_revision:
        raise config.RevisionConflict(cur_rev)
    norm = validate_network_payload({**payload, "schema_version": SCHEMA_VERSION, "revision": expected_revision + 1})
    path = network_config_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    data = (json.dumps(norm, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(str(tmp), str(path))
    return norm["revision"]
