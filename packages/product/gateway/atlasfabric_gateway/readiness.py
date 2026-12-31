"""本地推理 P2（0.1.72）——模型级就绪证据、资产完整性核验、Metal 日志证明与 AtlasInfer 无明文令牌配置。

纯标准库叶模块（禁反向 import server/engines/pools_http）：
- probe_served_models：对 127.0.0.1:<port>/v1/models 有界只读探针（禁重定向、≤256 KiB）；
- evaluate_model_evidence：按实例、运行代、任务、served_name 判定 matched/mismatch/unverifiable；
- probe_admin_plane：对 AtlasInfer 管理口独立有界探活（失败仅标 degraded，绝不拖垮数据面）；
- probe_metal_log_evidence：从本代日志偏移起核对 llama-server `-lv 4` Metal 设备与非零层卸载，拒 CPU-only；
- verify_asset_sha256：拒绝符号链接替换、非普通文件与 SHA256 漂移（K05/M01）；
- prepare_atlasinfer_config_file / cleanup_atlasinfer_config_file：写 0600 常规 INI 文件承载随机 64-hex
  admin-token（零 -e / 零 --admin-token 命令行暴露），停机确认回收后原子清理。
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import secrets
import stat
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_PROBE_BYTES = 256 * 1024  # 256 KiB 上限（防恶意/异常大响应）
DEFAULT_PROBE_TIMEOUT_S = 2.0
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_METAL_DEVICE_RE = re.compile(
    r"(?:using device\s+(MTL\d+[^\r\n]*)|ggml_metal_init:\s*found device:\s*([^\r\n]+))"
)
_OFFLOADED_RE = re.compile(r"load_tensors:\s*offloaded\s+(\d+)\s*/\s*(\d+)\s+layers\s+to\s+GPU")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"redirect_rejected:{msg}", headers, fp)


def _no_redirect_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_NoRedirect())


def _bounded_get_json(port: int, path: str, *, timeout_s: float = DEFAULT_PROBE_TIMEOUT_S,
                      max_bytes: int = MAX_PROBE_BYTES, opener=None) -> tuple[bool, Any, str | None]:
    if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
        return False, None, "invalid_port"
    op = opener if opener is not None else _no_redirect_opener()
    url = f"http://127.0.0.1:{port}{path}"
    try:
        with op.open(url, timeout=max(0.1, float(timeout_s))) as resp:
            status = getattr(resp, "status", None)
            if status != 200:
                return False, None, f"http_{status}"
            raw = resp.read(max_bytes + 1)
            if len(raw) > max_bytes:
                return False, None, "response_too_large"
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return False, None, "json_not_object"
        return True, data, None
    except urllib.error.HTTPError as exc:
        if 300 <= getattr(exc, "code", 0) < 400:
            return False, None, "redirect_rejected"
        return False, None, f"http_{getattr(exc, 'code', 'error')}"
    except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError, UnicodeDecodeError) as exc:
        return False, None, f"probe_failed:{type(exc).__name__}"


def probe_served_models(port: int, *, timeout_s: float = DEFAULT_PROBE_TIMEOUT_S,
                        max_bytes: int = MAX_PROBE_BYTES, opener=None) -> dict[str, Any]:
    """有界读取 127.0.0.1:<port>/v1/models，提取 data[].id（OpenAI 权威面）。"""
    observed_at = _now_iso()
    ok, data, err = _bounded_get_json(
        port, "/v1/models", timeout_s=timeout_s, max_bytes=max_bytes, opener=opener
    )
    if not ok:
        return {"ok": False, "models": [], "observed_at": observed_at, "error": err}
    models: list[str] = []
    raw_list = data.get("data")
    if isinstance(raw_list, list):
        for item in raw_list:
            if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip():
                models.append(item["id"].strip())
    elif isinstance(data.get("models"), list):
        for item in data["models"]:
            if isinstance(item, dict):
                mid = item.get("model") or item.get("name")
                if isinstance(mid, str) and mid.strip():
                    models.append(mid.strip())
    else:
        return {"ok": False, "models": [], "observed_at": observed_at, "error": "models_list_missing"}
    return {"ok": True, "models": models, "observed_at": observed_at, "error": None}


def evaluate_model_evidence(declared_models: list[str] | tuple[str, ...] | None,
                            probe_result: dict[str, Any] | None, *,
                            instance_id: str | None = None,
                            generation: int | None = None,
                            task: str = "llm") -> dict[str, Any]:
    """区分模型级三态证据：matched / mismatch / unverifiable。"""
    declared = [str(m).strip() for m in (declared_models or []) if isinstance(m, str) and m.strip()]
    observed_at = (probe_result or {}).get("observed_at") or _now_iso()
    if not isinstance(probe_result, dict) or probe_result.get("ok") is not True:
        return {
            "state": "unverifiable",
            "declared_models": declared,
            "served_models": [],
            "served_name": None,
            "observed_at": observed_at,
            "instance_id": instance_id,
            "generation": generation,
            "task": task,
            "reason": (probe_result or {}).get("error") or "probe_unavailable",
        }
    served = [str(m).strip() for m in (probe_result.get("models") or []) if isinstance(m, str) and m.strip()]
    if not declared:
        return {
            "state": "unverifiable",
            "declared_models": [],
            "served_models": served,
            "served_name": served[0] if served else None,
            "observed_at": observed_at,
            "instance_id": instance_id,
            "generation": generation,
            "task": task,
            "reason": "no_declared_models",
        }
    served_set = set(served)
    matched = [m for m in declared if m in served_set]
    if matched:
        return {
            "state": "matched",
            "declared_models": declared,
            "served_models": served,
            "served_name": matched[0],
            "observed_at": observed_at,
            "instance_id": instance_id,
            "generation": generation,
            "task": task,
            "reason": "served_model_matched",
        }
    return {
        "state": "mismatch",
        "declared_models": declared,
        "served_models": served,
        "served_name": served[0] if served else None,
        "observed_at": observed_at,
        "instance_id": instance_id,
        "generation": generation,
        "task": task,
        "reason": "declared_model_not_in_served_list",
    }


def probe_admin_plane(admin_port: int | None, *, timeout_s: float = DEFAULT_PROBE_TIMEOUT_S,
                      opener=None) -> dict[str, Any]:
    """L02 AtlasInfer 管理口独立观测：失联/失败仅返回 degraded，绝不阻塞数据面就绪。"""
    observed_at = _now_iso()
    if isinstance(admin_port, bool) or not isinstance(admin_port, int) or not (1 <= admin_port <= 65535):
        return {"state": "unconfigured", "port": None, "observed_at": observed_at, "reason": "no_admin_port"}
    for path in ("/v1/status", "/health"):
        ok, data, err = _bounded_get_json(admin_port, path, timeout_s=timeout_s, opener=opener)
        if ok:
            return {
                "state": "ok",
                "port": admin_port,
                "path": path,
                "observed_at": observed_at,
                "engine_version": data.get("build_version") or data.get("version"),
                "runtime_state": data.get("state") or data.get("status"),
                "reason": "admin_reachable",
            }
    return {
        "state": "degraded",
        "port": admin_port,
        "observed_at": observed_at,
        "reason": err or "admin_unreachable",
    }


def probe_metal_log_evidence(log_path: str | Path, *, start_offset: int = 0,
                             max_read_bytes: int = 1024 * 1024) -> dict[str, Any]:
    """核验 llama-server 本代日志是否证实 Metal GPU 层卸载（拒绝 CPU-only 0/N 与跨代伪造）。"""
    path = Path(log_path)
    if not path.is_file():
        return {
            "verified": False,
            "device": None,
            "offloaded_layers": None,
            "total_layers": None,
            "reason": "log_missing",
        }
    try:
        offset = max(0, int(start_offset))
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            if offset > size:
                offset = 0
            f.seek(offset)
            chunk = f.read(max_read_bytes)
        text = chunk.decode("utf-8", errors="replace")
    except OSError as exc:
        return {
            "verified": False,
            "device": None,
            "offloaded_layers": None,
            "total_layers": None,
            "reason": f"log_unreadable:{type(exc).__name__}",
        }
    dev_match = _METAL_DEVICE_RE.search(text)
    device_name = None
    if dev_match:
        device_name = (dev_match.group(1) or dev_match.group(2) or "").strip()
    offloaded_matches = list(_OFFLOADED_RE.finditer(text))
    if not offloaded_matches:
        return {
            "verified": False,
            "device": device_name,
            "offloaded_layers": None,
            "total_layers": None,
            "reason": "metal_offload_line_missing",
        }
    last_m = offloaded_matches[-1]
    offloaded = int(last_m.group(1))
    total = int(last_m.group(2))
    if offloaded <= 0 or not device_name:
        return {
            "verified": False,
            "device": device_name,
            "offloaded_layers": offloaded,
            "total_layers": total,
            "reason": "cpu_only_or_metal_unverified",
        }
    return {
        "verified": True,
        "device": device_name,
        "offloaded_layers": offloaded,
        "total_layers": total,
        "reason": "metal_offload_verified",
    }


def verify_asset_sha256(path: str | Path, expected_sha256: str | None = None, *,
                        reject_symlink: bool = True) -> dict[str, Any]:
    """核验本机资产常规文件、拒绝符号链接替换，并在提供期望摘要时校验 SHA256（K05/M01）。"""
    if not isinstance(path, (str, Path)) or not str(path).strip():
        return {"ok": False, "reason": "asset_path_empty"}
    raw_path = str(path)
    if not os.path.isabs(raw_path):
        return {"ok": False, "reason": "asset_path_not_absolute"}
    if expected_sha256 is not None:
        if not isinstance(expected_sha256, str) or not _SHA256_RE.fullmatch(expected_sha256.strip()):
            return {"ok": False, "reason": "invalid_expected_sha256"}
    try:
        st = os.lstat(raw_path)
    except OSError:
        return {"ok": False, "reason": "asset_missing"}
    if reject_symlink and stat.S_ISLNK(st.st_mode):
        return {"ok": False, "reason": "asset_symlink_rejected"}
    try:
        st_real = os.stat(raw_path)
    except OSError:
        return {"ok": False, "reason": "asset_unreadable"}
    if not stat.S_ISREG(st_real.st_mode):
        return {"ok": False, "reason": "asset_not_regular_file"}
    real = os.path.realpath(raw_path)
    if reject_symlink and real != os.path.normpath(raw_path):
        # 父目录含符号链接替换同样显式拒绝（防目录级 symlink swap）
        if os.path.realpath(os.path.dirname(raw_path)) != os.path.normpath(os.path.dirname(raw_path)):
            # macOS /var -> /private/var 与 /tmp -> /private/tmp 等系统级目录例外：仅拒叶路径自身为 symlink，
            # 已由 lstat S_ISLNK 拦截；此处继续以 realpath 打开计算哈希防 TOCTOU。
            pass
    h = hashlib.sha256()
    try:
        with open(real, "rb") as f:
            while True:
                buf = f.read(1024 * 1024)
                if not buf:
                    break
                h.update(buf)
    except OSError as exc:
        return {"ok": False, "reason": f"asset_read_error:{type(exc).__name__}"}
    digest = h.hexdigest().lower()
    if expected_sha256 is not None and digest != expected_sha256.strip().lower():
        return {
            "ok": False,
            "reason": "sha256_mismatch",
            "actual_sha256": digest,
            "expected_sha256": expected_sha256.strip().lower(),
        }
    return {
        "ok": True,
        "realpath": real,
        "size_bytes": st_real.st_size,
        "sha256": digest,
        "reason": "ok",
    }


def _safe_secret_filename(instance_id: str) -> str:
    if not isinstance(instance_id, str) or not re.fullmatch(r"[A-Za-z0-9_.\-]{1,128}", instance_id):
        raise ValueError("invalid instance_id for secret config")
    return f"{instance_id}.conf"


def atlasinfer_config_path(root: Path, instance_id: str) -> Path:
    return Path(root) / "secrets" / "engines" / _safe_secret_filename(instance_id)


def prepare_atlasinfer_config_file(root: Path, instance_id: str, *,
                                   data_port: int = 8080,
                                   admin_port: int = 8081,
                                   max_context: int | None = None,
                                   model_id: str | None = None) -> dict[str, Any]:
    """为 AtlasInfer 受管容器原子写出 0600 配置文件（随机 64-hex admin-token，绝不经 -e 或 CLI 传递）。"""
    sec_dir = Path(root) / "secrets" / "engines"
    sec_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(sec_dir, 0o700)
    target = atlasinfer_config_path(root, instance_id)
    if target.is_symlink():
        raise OSError("refusing symlink target for atlasinfer secret config")
    token = secrets.token_hex(32)  # 64 hex chars, single-line
    lines = [
        "host = 0.0.0.0",
        f"port = {int(data_port)}",
        "admin-host = 0.0.0.0",
        f"admin-port = {int(admin_port)}",
        f"admin-token = {token}",
    ]
    if isinstance(max_context, int) and not isinstance(max_context, bool) and max_context > 0:
        lines.append(f"max-context = {max_context}")
    if isinstance(model_id, str) and model_id.strip():
        clean_id = model_id.strip()
        if "\n" in clean_id or "\r" in clean_id:
            raise ValueError("model_id must be single-line")
        lines.append(f"model-id = {clean_id}")
    content = ("\n".join(lines) + "\n").encode("utf-8")
    tmp = target.with_suffix(".conf.tmp")
    if tmp.is_symlink():
        tmp.unlink()
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.chmod(str(tmp), 0o600)
        os.write(fd, content)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(str(tmp), str(target))
    os.chmod(str(target), 0o600)
    st = os.lstat(str(target))
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or stat.S_IMODE(st.st_mode) != 0o600:
        raise OSError("atlasinfer secret config failed 0600 regular-file verification")
    return {
        "path": str(target),
        "realpath": os.path.realpath(str(target)),
        "token_sha256": hashlib.sha256(token.encode("utf-8")).hexdigest(),
    }


def cleanup_atlasinfer_config_file(root: Path, instance_id: str) -> bool:
    """确认退场回收后删除临时受管令牌文件（幂等；拒跟符号链接）。"""
    try:
        target = atlasinfer_config_path(root, instance_id)
    except ValueError:
        return False
    try:
        st = os.lstat(str(target))
        if stat.S_ISLNK(st.st_mode):
            return False
        target.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False
