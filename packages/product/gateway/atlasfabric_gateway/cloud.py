# 云端能力块（0.1.5 P1）：cloud.json CAS 配置域 + secrets.env 0600 + 预设 + 逐 provider 指纹。
# 语义对照 IF cloud_discovery.py（v7.12.47 基线）；裁剪：预设不含 models 目录、无后台发现轮询。
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any

from .config import (  # noqa: F401  (load_root/cloud_path 复用导出)
    SecretTemplateError,
    _atomic_write,
    _read_json,
    cloud_path,
    load_root,  # noqa: F401
)

_secrets_lock = threading.Lock()


# ---------- cloud.json CAS 域（config.py 三件套模式） ----------
# 0.1.14 M-2：cloud_path 单点定义于 config.py（与 keys/security 域路径同处），
# 此处导入复用（cloud.cloud_path 既有引用面保持不变）。


def read_cloud(root: Path) -> dict[str, Any]:
    path = cloud_path(root)
    if not path.exists():
        return {"revision": 0, "providers": {}, "retired_aliases": {}}
    data = _read_json(path)
    body = data.get("cloud", {})
    return {
        "revision": int(data.get("revision", 0)),
        "providers": body.get("providers", {}),
        "retired_aliases": body.get("retired_aliases", {}),
    }


def write_cloud(root: Path, next_body: dict[str, Any], expected_revision: int) -> int:
    from .config import _cas_write

    return _cas_write(cloud_path(root), "cloud", "cloud", next_body, expected_revision)


# ---------- secrets（<root>/secrets/cloud_secrets.env，0600） ----------

def secrets_path(root: Path) -> Path:
    return root / "secrets" / "cloud_secrets.env"


def secrets_all(root: Path) -> dict[str, str]:
    path = secrets_path(root)
    if not path.exists():
        return {}
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        out[key.strip()] = value
    return out


def secrets_get(root: Path, name: str) -> str | None:
    return secrets_all(root).get(name)


def _secrets_rewrite(root: Path, secrets: dict[str, str]) -> None:
    path = secrets_path(root)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for key in sorted(secrets):
                f.write(f"{key}={secrets[key]}\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")


def secrets_set(root: Path, name: str, value: str) -> None:
    # 终审 C3：env 名/值形态先验（name 形态保证 dotenv 往返；值不得含换行）
    if not isinstance(name, str) or not _ENV_NAME_RE.match(name):
        raise ValueError(f"非法 secret 名（须形如 ATLASFABRIC_*_KEY）：{name!r}")
    if not isinstance(value, str) or "\n" in value or "\r" in value:
        raise ValueError("secret 值不得包含换行")
    if "${" in value:
        # H1（0.1.31 D4/C3 强制修正=双写口）：本口为 provider 创建/替换的
        # 独立第二写口，与 config.write_secret 同则拒收模板形态（Mac M1
        # 实测踩点即此口——单门会漏）。
        raise SecretTemplateError(
            "secret 值含 ${ 模板形态（IF 代模板串，AF 不解析）——"
            "请写入明文密值或在 IF 侧展开后再录入")
    with _secrets_lock:
        secrets = secrets_all(root)
        secrets[name] = value
        _secrets_rewrite(root, secrets)
        # 回读校验：重写后必须能取回同值（半写/编码事故当场暴露）
        if secrets_all(root).get(name) != value:
            raise RuntimeError("secrets 回读校验失败（写入未生效）")


def secrets_delete(root: Path, name: str) -> None:
    with _secrets_lock:
        secrets = secrets_all(root)
        if name not in secrets:
            return
        del secrets[name]
        _secrets_rewrite(root, secrets)


# ---------- 预设（包内默认 + 用户整体覆盖） ----------

def load_presets(root: Path) -> dict[str, dict[str, Any]]:
    override = root / "config" / "cloud_presets.json"
    source = override if override.exists() else Path(__file__).parent / "cloud_presets.json"
    data = _read_json(source)
    presets = data.get("presets")
    if not isinstance(presets, dict):
        raise ValueError(f"预设文件形态非法（缺 presets 对象）：{source.name}")
    return presets


# ---------- 逐 provider 指纹（记录内容哈希，非文件字节/域修订） ----------

def provider_fingerprint(record: dict[str, Any]) -> str:
    # A5（2026-12-16）：cred_gen 为凭据代际号（独立无秘密版本号）——
    # 管理语义指纹不随凭据轮转变化（契约 §3 凭据提交行；与 v1.2 §2.6
    # candidates 排除同则）。
    canonical = json.dumps(
        {k: v for k, v in record.items() if k != "cred_gen"},
        sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


# ---------- 可达地板（IF 7.9.1 语义：specs ∪ enabled_models，发现失败不收缩） ----------

def floor_models(provider_record: dict[str, Any]) -> list[str]:
    """可达集 = enabled_models ∪ model_specs 键 − disabled_models，顺序去重。

    disabled_models（Q09 #3 收口，0.1.44）：provider 级可选停用集——缺省/空
    → 行为与旧 union 100% 一致（存量零行为差）。声明面 model_specs 键停用后
    不进地板（发布/直路由/入池全走 floor_models 消费点 → 停用自动退出）。"""
    disabled = set(provider_record.get("disabled_models") or [])
    out: list[str] = []
    for name in provider_record.get("enabled_models") or []:
        if name and name not in out and name not in disabled:
            out.append(name)
    for name in (provider_record.get("model_specs") or {}):
        if name and name not in out and name not in disabled:
            out.append(name)
    return out


# ---------- 别名校验（IF validate_alias 语义；保留前缀 fabric- 为 IF 兼容 + 导入路径） ----------

_ALIAS_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._:@-")


def validate_alias(
    alias: str,
    *,
    local_names: set[str],
    pool_names: set[str],
    provider_floor: set[str],
    other_aliases: set[str],
    retired_aliases: set[str],
) -> str:
    """合法返回 ""，否则返回用户可读原因。"""
    if not alias:
        return "别名不能为空"
    if "/" in alias or any(c.isspace() for c in alias):
        return "别名不能含 / 或空白"
    if not set(alias) <= _ALIAS_CHARS:
        return "别名含非法字符（允许字母数字与 . _ : @ -）"
    if alias.startswith("fabric-"):
        return "别名保留前缀 fabric-"
    if alias in provider_floor:
        return "别名与该 provider 可达模型同名"
    if alias in local_names:
        return "别名与本地模型同名"
    if alias in pool_names:
        return "别名与路由池同名"
    if alias in other_aliases:
        return "别名已被其他模型使用"
    if alias in retired_aliases:
        return "别名已退役（不自动复活）"
    return ""


# ---------- 云模型解析（别名 → spec 短名翻译 → 精确全名，first-wins，仅 enabled） ----------

def resolve_cloud_model(providers: dict[str, dict[str, Any]], name: str) -> tuple[str, str] | None:
    for pname, rec in providers.items():
        if not rec.get("enabled", True):
            continue
        target = (rec.get("aliases") or {}).get(name)
        if target and target in floor_models(rec):
            # 块3 T4（§1.1 单目标解析）：别名指向 spec 短名时同样规范化为
            # model_id——别名与直连短名必须转发同一规范 ID（记账仍用客户端
            # 请求名）；指向普通 enabled 名则无规范形可归一，原样返回。
            spec = (rec.get("model_specs") or {}).get(target)
            if spec and spec.get("model_id"):
                target = spec["model_id"]
            return (pname, target)
    for pname, rec in providers.items():
        if not rec.get("enabled", True):
            continue
        spec = (rec.get("model_specs") or {}).get(name)
        if spec and spec.get("model_id"):
            return (pname, spec["model_id"])
    for pname, rec in providers.items():
        if not rec.get("enabled", True):
            continue
        if name in floor_models(rec):
            return (pname, name)
    return None


# ---------- 密钥 env 命名（AF 前缀；IF _env_key_for_provider 同构） ----------

def env_key_for_provider(name: str) -> str:
    return "ATLASFABRIC_" + name.upper().replace("-", "_") + "_KEY"


def key_source_of(rec: dict[str, Any], secrets: dict[str, str], environ=None) -> str:
    """managed（secrets 文件在管）/ external（仅环境变量）/ unset。"""
    import os as _os
    env = environ if environ is not None else _os.environ
    key_env = rec.get("key_env_var") or ""
    if not key_env:
        return "unset"
    if key_env in secrets:
        return "managed"
    if env.get(key_env):
        return "external"
    return "unset"


# ---------- 序列化（GET /admin/cloud/providers 形状；明文 key 永不出响应） ----------

def serialize_providers(
    providers: dict[str, dict[str, Any]],
    secrets: dict[str, str],
    candidates: dict[str, list[str]] | None = None,
    last_discovery: str | None = None,
    environ=None,
) -> dict[str, Any]:
    candidates = candidates or {}
    out_providers: list[dict[str, Any]] = []
    models: list[dict[str, Any]] = []
    for name, rec in providers.items():
        floor = floor_models(rec)
        specs = rec.get("model_specs") or {}
        routable_caps = {}
        for short, spec in specs.items():
            caps: dict[str, Any] = {}
            for attr in ("supports_vision", "supports_tools"):
                if attr in spec:
                    caps[attr] = spec[attr]
            if caps:
                routable_caps[spec.get("model_id") or short] = caps
        entry = {
            "name": name,
            "enabled": rec.get("enabled", True),
            "preset_id": rec.get("preset_id"),
            "display_name": rec.get("display_name"),
            "openai_base": rec.get("openai_base"),
            "anthropic_base": rec.get("anthropic_base"),
            # Q03 #21：鉴权 scheme 投影（缺省显式化——console 编辑面回显用）
            "anthropic_auth": rec.get("anthropic_auth") or "x-api-key",
            "timeout": rec.get("timeout", 600),
            "discovery_enabled": rec.get("discovery_enabled", True),
            "discovery_interval": rec.get("discovery_interval", 3600),
            "include_pattern": rec.get("include_pattern"),
            "enabled_models": list(rec.get("enabled_models") or []),
            # 终审 I-E5：线形状 = 数组（console CloudModelSpec[]，id 键为主键）
            "model_specs": [{"id": short, **spec} for short, spec in specs.items()],
            # Q09 #3：provider 级停用集投影（声明面徽章/启停控件回显用）
            "disabled_models": list(rec.get("disabled_models") or []),
            "aliases": dict(rec.get("aliases") or {}),
            "routable_caps": routable_caps,
            "candidates": list(candidates.get(name) or []),
            "routable_count": len(floor),
            "model_count": len(floor),
            "key_env_var": rec.get("key_env_var"),
            "key_source": key_source_of(rec, secrets, environ),
            "key_env_set": bool(rec.get("key_env_var")
                                and (rec["key_env_var"] in secrets
                                     or (environ or os.environ).get(rec["key_env_var"]))),
            "config_fingerprint": provider_fingerprint(rec),
        }
        out_providers.append(entry)
        for m in floor:
            models.append({
                "provider": name,
                "model_id": m,
                "openai_available": bool(rec.get("openai_base")),
                "anthropic_available": bool(rec.get("anthropic_base")),
            })
    return {"providers": out_providers, "models": models,
            "total_cloud_models": len(models), "last_discovery": last_discovery}


# ---------- 连通性探针（urllib；SSRF 守卫拒 metadata 地址） ----------

_PASS_STATUSES = ("ok", "ok_no_listing", "rate_limited")


def probe_target_reject_reason(url: str) -> str | None:
    """探针出站守卫（S6b-1 提取复用：cloud.probe 既有守卫同一口径）——
    管理面连通性探针与余量探针（quota.probe_provider_quota）共用：拒绝云
    元数据地址 169.254.169.254。返回拒绝原因，None = 放行。"""
    base = (url or "").rstrip("/")
    if not base.startswith(("http://", "https://")):
        return "URL 必须以 http(s):// 开头"
    host = base.split("//", 1)[1].split("/", 1)[0].split(":")[0]
    if host == "169.254.169.254":
        return "拒绝探测云元数据地址"
    return None


def upstream_face_path(base: str, suffix: str) -> str:
    """0.1.30 首项（#129 实测后续，Mac fabric-reviewer）：探测面路径单写口——
    AF 裸 base 约定（base 不带 /v1；路由桥自拼 /v1 前缀）与 /v1 尾缀 base
    双约定下，探测面（列模型/补全 × openai/anthropic 四位）与路由桥路径
    永不分叉（R2 验收③「探测⇔路由一致」的路径层前提）。
    规则：base 尾 /v1 → 直拼 suffix；裸 base → 拼 /v1 + suffix。"""
    tail_base = base.rstrip("/")
    return tail_base + (suffix if tail_base.endswith("/v1") else "/v1" + suffix)


def masked_auth(api_key: str, protocol: str,
                anthropic_auth: str | None = None) -> str:
    """0.1.29 F07：分阶段记录用脱敏头型（零明文 key）。
    Q03 #21（T7 回执观察项收编）：anthropic 面掩码文案感知 scheme——
    bearer 模式写 Bearer 形（实发头同源 apply_upstream_auth；x-api-key
    缺省文案不变）。"""
    if not api_key:
        return "unset"
    tail = api_key[-4:] if len(api_key) >= 4 else "****"
    if protocol == "anthropic":
        if normalise_anthropic_auth(anthropic_auth) == "bearer":
            return f"Bearer ****{tail} + anthropic-version: 2023-06-01"
        return f"x-api-key ****{tail} + anthropic-version: 2023-06-01"
    return f"Bearer ****{tail}"


ANTHROPIC_AUTH_SCHEMES = ("x-api-key", "bearer")


def normalise_anthropic_auth(value: Any) -> str:
    """Q03 #21 契约①：anthropic_auth 字段规范化——None/缺省 → "x-api-key"
    （现行为逐字节不变）；枚举外 fail-closed（写面拒收）。"""
    if value is None:
        return "x-api-key"
    if value not in ANTHROPIC_AUTH_SCHEMES:
        raise ValueError(
            f"anthropic_auth 须为 {'|'.join(ANTHROPIC_AUTH_SCHEMES)}"
            f"（或缺省=x-api-key）：{value!r}")
    return value


def apply_upstream_auth(headers: dict, bridge, anthropic_path: bool,
                        credential: str,
                        anthropic_auth: str | None = None) -> None:
    """Q03 #21 契约①四站单写口（池面/直路面/OAuth 切号/探针同源——评审
    fresh-context 收编第四站 _set_auth_header）：anthropic 原生面（reverse 桥
    或非桥 anthropic 入站）恒发 anthropic-version（协议版本头非鉴权头，两
    scheme 同发），凭据头按 anthropic_auth 选（x-api-key 缺省=现行为逐字节
    不变 | bearer=#21 Bearer-only MaaS 形）；openai 面/正向桥恒 Authorization
    Bearer（openai 协议无 x-api-key 形，anthropic_auth 不管辖）。先清双头
    再写（切号改写站语义保持）。"""
    headers.pop("Authorization", None)
    headers.pop("x-api-key", None)
    if bridge == "reverse" or (bridge is False and anthropic_path):
        headers["anthropic-version"] = "2023-06-01"
        scheme = normalise_anthropic_auth(anthropic_auth)
        if credential:
            if scheme == "bearer":
                headers["Authorization"] = f"Bearer {credential}"
            else:
                headers["x-api-key"] = credential
    else:
        if credential:
            headers["Authorization"] = f"Bearer {credential}"


def _probe_grade(status: str) -> str:
    """0.1.29 F10：探测结果分级（与 pass 门语义分立——429≠正常）。"""
    return {"ok": "available", "ok_no_listing": "available",
            "rate_limited": "limited", "auth_failed": "auth_failed",
            "model_unavailable": "unavailable"}.get(status, "error")


def probe(url: str, api_key: str, protocol: str, probe_model: str | None,
          timeout: float = 30.0,
          anthropic_auth: str | None = None,
          *,
          egress_request=None) -> dict[str, Any]:
    """对 base 探测：列模型 + 1-token 补全。pass = ok|ok_no_listing|rate_limited（IF 词族）。
    probe_model=None → listing-only（onboarding 连通性：列模型 200 即通过，不猜补全）。
    0.1.29（#128 评审 F07/F10/④）：签名去硬编码默认（取值链单写口在 server 侧
    _cloud_probe_model）；结果增 `stages`（发现/补全分阶段：路径+码+脱敏头型）与
    `grade`（available/limited/auth_failed/unavailable/unverified_inference/error）；
    列模型 URL 按协议适配（anthropic 裸 base → /v1/models，尾 /v1 与 openai 不变）。
    Q03 #21：anthropic 面鉴权头经 apply_upstream_auth 单写口（anthropic_auth
    缺省 x-api-key=现行为；bearer=#21 形）——探测⇔路由一致（D4）。
    Phase 6 N3：支持 egress_request(method, url, headers, content, timeout) ->
    (status, body_bytes) 注入受控出口传输；缺省回落明确禁环境代理的 opener。"""
    import urllib.error as _ue
    import urllib.request as _ur

    class _NoRedir(_ur.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    def _do_req(method: str, target: str, hdrs: dict[str, str],
                content: bytes | None) -> tuple[int, bytes]:
        if egress_request is not None:
            return egress_request(method, target, hdrs, content, timeout)
        req = _ur.Request(target, data=content, headers=hdrs, method=method)
        opener = _ur.build_opener(_ur.ProxyHandler({}), _NoRedir())
        try:
            with opener.open(req, timeout=timeout) as r:
                return int(r.status), r.read(1024 * 1024)
        except _ue.HTTPError as he:
            return int(he.code), he.read(65536)

    base = (url or "").rstrip("/")
    reason = probe_target_reject_reason(base)
    if reason is not None:
        return {"status": "error", "pass": False, "message": reason}
    headers = {"Content-Type": "application/json"}
    if api_key:
        if protocol == "anthropic":
            apply_upstream_auth(headers, False, True, api_key, anthropic_auth)
        else:
            apply_upstream_auth(headers, False, False, api_key)
    auth_masked = masked_auth(api_key, protocol, anthropic_auth)
    stages: dict[str, Any] = {}
    listed = 0
    listing_ok = False
    listing_path = upstream_face_path(base, "/models")
    try:
        st_code, raw_body = _do_req("GET", listing_path, headers, None)
        stages["listing"] = {"path": listing_path[len(base):], "protocol": protocol,
                             "http_status": st_code, "auth": auth_masked}
        if st_code == 200:
            listing_ok = True
            try:
                listed = len(json.loads(raw_body).get("data") or [])
            except Exception:
                listed = 0
        elif st_code in (401, 403):
            return {"status": "auth_failed", "pass": False, "http_status": st_code,
                    "message": "鉴权失败（检查 key）", "stages": stages,
                    "grade": "auth_failed"}
        elif st_code == 429:
            return {"status": "rate_limited", "pass": True, "http_status": st_code,
                    "message": "限流（key 有效性的旁证）", "stages": stages,
                    "grade": "limited"}
        elif st_code == 404:
            listing_ok = False  # 无列模型端点：靠补全探测
    except Exception as e:
        err_kind = getattr(e, "error_kind", None)
        stages["listing"] = {"path": listing_path[len(base):], "protocol": protocol,
                             "http_status": None, "auth": auth_masked,
                             "error": err_kind or str(e)}
        if getattr(e, "proxy_error", False):
            return {"status": "error", "pass": False,
                    "message": err_kind or "proxy_error",
                    "stages": stages, "grade": "unavailable"}
        # 列表失败不终判：仍试补全（ok_no_listing 语义）
    if probe_model is None:
        # listing-only（终审 I-E6）：onboarding 连通性以列模型为准，不猜补全模型
        if listing_ok:
            return {"status": "ok", "pass": True, "http_status": 200,
                    "model_count": listed,
                    "message": "列模型探针通过（未指定 probe_model，跳过补全）",
                    "stages": stages, "grade": "unverified_inference"}
        return {"status": "error", "pass": False, "message": "列模型不可用（未指定 probe_model）",
                "stages": stages, "grade": "error"}
    # 1-token 补全
    # A-B11（R-T9-3）双约定经 upstream_face_path 单写口归一（0.1.30 首项：
    # openai 面 /v1 前缀镜像补齐—— anthropic 注释语义不变，IF forwarder 同构）
    completion_suffix = "/messages" if protocol == "anthropic" else "/chat/completions"
    probe_url, body = upstream_face_path(base, completion_suffix), {
        "model": probe_model, "max_tokens": 1,
        "messages": [{"role": "user", "content": "ping"}]}
    try:
        st_code, _ = _do_req("POST", probe_url, headers, json.dumps(body).encode())
        stages["completion"] = {"path": probe_url[len(base):], "protocol": protocol,
                                "http_status": st_code, "auth": auth_masked,
                                "model": probe_model}
        if 200 <= st_code < 300:
            status = "ok" if listing_ok or listed else "ok_no_listing"
            return {"status": status, "pass": True, "http_status": st_code,
                    "model_count": listed, "message": "探测通过",
                    "stages": stages, "grade": "available"}
        if st_code in (401, 403):
            return {"status": "auth_failed", "pass": False, "http_status": st_code,
                    "message": "鉴权失败（检查 key）", "stages": stages,
                    "grade": "auth_failed"}
        if st_code == 429:
            return {"status": "rate_limited", "pass": True, "http_status": st_code,
                    "message": "限流（key 有效性的旁证）", "stages": stages,
                    "grade": "limited"}
        if st_code == 404:
            return {"status": "model_unavailable", "pass": False, "http_status": st_code,
                    "message": f"探测模型不可用（{probe_model}）", "stages": stages,
                    "grade": "unavailable"}
        return {"status": "error", "pass": False, "http_status": st_code,
                "message": f"上游返回 {st_code}", "stages": stages, "grade": "error"}
    except Exception as e:
        err_kind = getattr(e, "error_kind", None)
        stages["completion"] = {"path": probe_url[len(base):], "protocol": protocol,
                                "http_status": None, "auth": auth_masked,
                                "model": probe_model, "error": err_kind or str(e)}
        if getattr(e, "proxy_error", False):
            return {"status": "error", "pass": False,
                    "message": err_kind or "proxy_error",
                    "stages": stages, "grade": "unavailable"}
        return {"status": "error", "pass": False, "message": f"上游不可达：{e}",
                "stages": stages, "grade": "error"}


def probe_passes_for_update(result: dict[str, Any]) -> bool:
    """provider-update 探针门（IF 语义）：pass = ok 或 model_unavailable+403（key 有效但模型不在）。"""
    return bool(result.get("pass")) or (
        result.get("status") == "model_unavailable" and result.get("http_status") == 403)
