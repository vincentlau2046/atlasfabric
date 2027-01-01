"""P4（0.1.74）Linux AtlasInfer 只读 9 字段 RSI 诊断适配器（L04 / K12）。

架构边界（K12）：
  - 本模块为纯只读诊断叶模块，严禁 import server / pools / pools_http /
    *_handlers，严禁写任何配置域、租约账本、引擎状态或路由健康账本；
  - 仅允许以只读 GET 访问受管 AtlasInfer 实例登记的回环管理口
    ``http://127.0.0.1:<admin_port>/v1/status``，拒绝 HTTP 重定向，限制耗时
    （默认 1.5s，上限 2.0s）与响应体积（上限 256 KiB）；
  - 输出严格限定 9 字段白名单（``RSI_OUTPUT_FIELDS``），剥离全部内部调试、
    原始配置、文件路径与凭据字段；未核实或类型不符的字段诚实返回 ``None``。
"""
from __future__ import annotations

import json
import os
import socket
import stat
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import readiness

RSI_OUTPUT_FIELDS: tuple[str, ...] = (
    "deployment_id",
    "runtime_generation",
    "observed_at",
    "collection_state",
    "reason_code",
    "engine_version",
    "runtime_state",
    "served_model",
    "queue_depth",
)

# 实测 atlasinfer:0.2.26-sm120a GET :admin/v1/status 响应映射表（四键核实）
ATLASINFER_STATUS_FIELD_MAP: dict[str, str] = {
    "build_version": "engine_version",
    "state": "runtime_state",
    "model_id": "served_model",
    "queued_requests": "queue_depth",
}

MAX_RSI_BODY_BYTES = 256 * 1024
DEFAULT_RSI_TIMEOUT_S = 1.5
MAX_RSI_TIMEOUT_S = 2.0


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _no_redirect_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _NoRedirectHandler(),
    )


def _base_payload(deployment_id: str, runtime_generation: int | None,
                  collection_state: str, reason_code: str | None, *,
                  engine_version: str | None = None,
                  runtime_state: str | None = None,
                  served_model: str | None = None,
                  queue_depth: int | None = None) -> dict[str, Any]:
    out = {
        "deployment_id": deployment_id,
        "runtime_generation": runtime_generation,
        "observed_at": _now_iso(),
        "collection_state": collection_state,
        "reason_code": reason_code,
        "engine_version": engine_version,
        "runtime_state": runtime_state,
        "served_model": served_model,
        "queue_depth": queue_depth,
    }
    assert tuple(out.keys()) == RSI_OUTPUT_FIELDS
    return out


def _read_admin_token_from_file(path_str: str | None) -> str | None:
    """只读提取受管 0600 配置文件中的 admin-token（拒绝符号链接，永不入日志/响应）。"""
    if not isinstance(path_str, str) or not path_str.strip():
        return None
    try:
        st = os.lstat(path_str)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return None
    try:
        with open(path_str, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, _, v = s.partition("=")
                if k.strip() == "admin-token":
                    tok = v.strip()
                    if tok and "\n" not in tok and "\r" not in tok:
                        return tok
    except OSError:
        return None
    return None


def _cap_str(val: Any, max_len: int) -> str | None:
    if not isinstance(val, str):
        return None
    s = val.strip()
    if not s:
        return None
    return s[:max_len]


def _nonneg_int(val: Any) -> int | None:
    if isinstance(val, bool) or not isinstance(val, int) or val < 0:
        return None
    return val


def _project_atlasinfer_status(raw: Any) -> tuple[bool, dict[str, Any]]:
    """把 atlasinfer:0.2.26 /v1/status 原始对象严格投影到 4 个指标位。

    若响应对象不含任何已核实键（build_version/state/model_id/queued_requests），
    判定 schema_mismatch（返回 (False, 全 None)）；缺失或类型非法位诚实置 None。
    """
    if not isinstance(raw, dict):
        return False, {
            "engine_version": None,
            "runtime_state": None,
            "served_model": None,
            "queue_depth": None,
        }
    has_any = any(k in raw for k in ATLASINFER_STATUS_FIELD_MAP)
    if not has_any:
        return False, {
            "engine_version": None,
            "runtime_state": None,
            "served_model": None,
            "queue_depth": None,
        }
    return True, {
        "engine_version": _cap_str(raw.get("build_version"), 128),
        "runtime_state": _cap_str(raw.get("state"), 64),
        "served_model": _cap_str(raw.get("model_id"), 256),
        "queue_depth": _nonneg_int(raw.get("queued_requests")),
    }


def _fetch_loopback_status(admin_port: int, *, token: str | None = None,
                           timeout_s: float = DEFAULT_RSI_TIMEOUT_S,
                           max_bytes: int = MAX_RSI_BODY_BYTES,
                           opener=None) -> tuple[str, str | None, Any]:
    """有界、无重定向、回环只读 GET /v1/status。

    返回 (status_tag, reason_code, parsed_json_or_None):
      - ("ok", None, dict)
      - ("degraded", reason, None)
      - ("unavailable", reason, None)
    """
    bounded_timeout = max(0.05, min(float(timeout_s), MAX_RSI_TIMEOUT_S))
    url = f"http://127.0.0.1:{int(admin_port)}/v1/status"
    req = urllib.request.Request(url, method="GET")
    req.add_header("Accept", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    op = opener if opener is not None else _no_redirect_opener()
    try:
        with op.open(req, timeout=bounded_timeout) as resp:
            code = getattr(resp, "status", 200)
            if 300 <= code < 400:
                return "degraded", "redirect_rejected", None
            if code != 200:
                return "degraded", "http_error", None
            raw = resp.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            return "degraded", "redirect_rejected", None
        return "degraded", "http_error", None
    except socket.timeout:
        return "degraded", "admin_timeout", None
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in str(reason).lower():
            return "degraded", "admin_timeout", None
        return "unavailable", "admin_unreachable", None
    except TimeoutError:
        return "degraded", "admin_timeout", None
    except OSError:
        return "unavailable", "admin_unreachable", None

    if len(raw) > max_bytes:
        return "degraded", "response_too_large", None
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return "degraded", "invalid_json", None
    if not isinstance(parsed, dict):
        return "degraded", "invalid_json", None
    return "ok", None, parsed


def collect_rsi_diagnostics(deployment_id: str, spec: dict[str, Any], *,
                            mgr,
                            expected_generation: int | None = None,
                            expected_instance_id: str | None = None,
                            timeout_s: float = DEFAULT_RSI_TIMEOUT_S,
                            max_bytes: int = MAX_RSI_BODY_BYTES,
                            opener=None) -> dict[str, Any]:
    """采集单个已登记 AtlasInfer 实例的只读 9 字段 RSI 诊断（零副作用）。"""
    if not isinstance(spec, dict) or spec.get("managed_adapter") != "atlasinfer":
        return _base_payload(deployment_id, None, "ineligible", "not_atlasinfer")

    entry = None
    try:
        entry = mgr.store.read()["engines"].get(deployment_id)
    except Exception:
        entry = None
    cur_gen = entry.get("generation") if isinstance(entry, dict) else None
    cur_inst = entry.get("instance_id") if isinstance(entry, dict) else None

    if expected_instance_id is not None and expected_instance_id != cur_inst:
        return _base_payload(deployment_id, cur_gen, "ineligible", "instance_mismatch")

    if expected_generation is not None and expected_generation != cur_gen:
        return _base_payload(deployment_id, cur_gen, "stale_generation", "stale_generation")

    try:
        kind, _ = mgr.classify(deployment_id, spec)
    except Exception:
        kind = "stopped"
    if kind != "owned" or not isinstance(entry, dict):
        return _base_payload(deployment_id, cur_gen, "unavailable", "not_running")

    admin_port = spec.get("admin_port")
    if isinstance(admin_port, bool) or not isinstance(admin_port, int) or not (1 <= admin_port <= 65535):
        return _base_payload(deployment_id, cur_gen, "unavailable", "admin_port_unconfigured")

    cfg_path = entry.get("admin_config_path")
    if not cfg_path and isinstance(cur_inst, str) and cur_inst:
        try:
            candidate = readiness.atlasinfer_config_path(Path(mgr.root), cur_inst)
            if candidate.exists():
                cfg_path = str(candidate)
        except Exception:
            cfg_path = None
    token = _read_admin_token_from_file(cfg_path)

    state, reason, parsed = _fetch_loopback_status(
        admin_port, token=token, timeout_s=timeout_s, max_bytes=max_bytes, opener=opener)
    if state != "ok":
        return _base_payload(deployment_id, cur_gen, state, reason)

    matched, fields = _project_atlasinfer_status(parsed)
    if not matched:
        return _base_payload(deployment_id, cur_gen, "degraded", "schema_mismatch")

    return _base_payload(
        deployment_id, cur_gen, "ok", None,
        engine_version=fields["engine_version"],
        runtime_state=fields["runtime_state"],
        served_model=fields["served_model"],
        queue_depth=fields["queue_depth"],
    )
