"""AtlasInfer 分模型全长上下文 Coding Agent 内置典配目录、规划器、受管导入、场景一键切换与 CLI 入口。

规格事实源：docs/sdd/2027-01-02-atlasinfer-model-presets-and-cli/
- requirements.md（REQ-AF-PRESET-01..08）
- preset-config-spec.md（三层优先级、白名单/黑名单、分模型能力互斥、零 Swap 三层内存配比、标准化错误码）
- cli-and-api-contract.md（atlasfabric preset CLI 与 /admin/engines/presets* 原生 API）

依赖纪律：纯标准库，严禁反向 import server（server/engine_handlers → 本模块单向）。
"""
from __future__ import annotations

import argparse
import copy
import datetime as _dt
import hashlib
import json
import math
import os
import re
import stat
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import config, connect, device, readiness

DEFAULT_CATALOG_PATH = Path(__file__).resolve().parent / "atlasinfer_presets.json"
DEFAULT_MIN_BUILTIN_CONTEXT = 262144
DEFAULT_PREFILL_CHUNK_MULTIPLE = 128

_ENGINE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_CUSTOM_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_CONTROL_OR_NEWLINE_RE = re.compile(r"[\r\n\x00-\x1f\x7f]")


def preset_fingerprint(tuning_ini: str) -> str:
    """计算已渲染 tuning.conf 的稳定 SHA-256 指纹（用于容器 af.preset_fingerprint 防漂移）。"""
    return hashlib.sha256(tuning_ini.encode("utf-8")).hexdigest()


def _custom_presets_root(root: Path) -> Path:
    return Path(root) / "presets" / "custom"


def _parse_custom_id(raw: str) -> tuple[str, str]:
    """解析 custom:<model_id>/<name> 或 <model_id>/<name> → (model_id, name)。"""
    s = (raw or "").strip()
    if s.startswith("custom:"):
        s = s[len("custom:"):]
    if "/" not in s:
        raise PresetError(
            "invalid_preset_schema",
            f"自定义模式标识须为 custom:<model_id>/<name> 或 <model_id>/<name>：{raw!r}",
            http=400,
        )
    mid, name = s.split("/", 1)
    mid, name = mid.strip(), name.strip()
    if not _CUSTOM_NAME_RE.fullmatch(mid) or not _CUSTOM_NAME_RE.fullmatch(name):
        raise PresetError(
            "invalid_preset_schema",
            f"自定义模式 model_id 或 name 含非法字符：{raw!r}",
            http=400,
        )
    return mid, name


def _custom_preset_path(root: Path, model_id: str, name: str) -> Path:
    if not _CUSTOM_NAME_RE.fullmatch(model_id) or not _CUSTOM_NAME_RE.fullmatch(name):
        raise PresetError("invalid_preset_schema", f"非法自定义模式路径：{model_id}/{name}", http=400)
    return _custom_presets_root(root) / model_id / f"{name}.json"


def list_custom_presets(root: Path | None, *, model_id: str | None = None) -> list[dict[str, Any]]:
    """列出 <root>/presets/custom/ 下所有合法用户自定义模式预设（跳过软链/损坏项）。"""
    if root is None:
        return []
    base = _custom_presets_root(root)
    if not base.is_dir() or base.is_symlink():
        return []
    out: list[dict[str, Any]] = []
    for mdir in sorted(base.iterdir()):
        if mdir.is_symlink() or not mdir.is_dir():
            continue
        if model_id and mdir.name != model_id:
            continue
        for f in sorted(mdir.glob("*.json")):
            try:
                st = os.lstat(f)
                if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                    continue
                rec = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(rec, dict) and isinstance(rec.get("preset_id"), str):
                    out.append(rec)
            except (OSError, ValueError):
                continue
    return out


def save_custom_preset(
    root: Path,
    payload: dict[str, Any],
    *,
    catalog: dict[str, Any] | None = None,
    host_hw: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    """创建或更新用户自定义模式预设 custom:<model_id>/<name>（REQ-AF-PRESET-09）。"""
    if not isinstance(payload, dict):
        raise PresetError("invalid_preset_schema", "请求体必须为 JSON 对象", http=400)
    cat = catalog if catalog is not None else load_catalog()
    models = cat["models"]

    raw_target = payload.get("preset_id") or payload.get("target")
    mid = payload.get("model_id")
    name = payload.get("name")
    if raw_target and (not mid or not name):
        mid, name = _parse_custom_id(str(raw_target))
    if not isinstance(mid, str) or not isinstance(name, str) or not mid.strip() or not name.strip():
        raise PresetError("invalid_preset_schema", "必须提供 model_id 与 name（或 preset_id）", http=400)
    mid, name = mid.strip(), name.strip()
    if not _CUSTOM_NAME_RE.fullmatch(name):
        raise PresetError("invalid_preset_schema", f"自定义模式名称非法：{name!r}", http=400)
    if mid not in models:
        raise PresetError("unknown_preset_id", f"未知模型：{mid}", http=404, exit_code=2)

    mrec = models[mid]
    base_pid = payload.get("base_preset_id") or payload.get("from_preset_id") or mrec.get("default_preset_id")
    base_preset, _, _ = resolve_preset(str(base_pid), catalog=cat, root=root)
    if base_preset["model_id"] != mid:
        raise PresetError(
            "preset_model_mismatch",
            f"基础典配 {base_preset['preset_id']} 属于模型 {base_preset['model_id']}，不能用于 {mid}",
            http=422,
        )

    tuning = copy.deepcopy(base_preset["tuning"])
    overrides = payload.get("tuning") if isinstance(payload.get("tuning"), dict) else {}
    for k, v in overrides.items():
        tuning[k] = v
    if payload.get("max_concurrency") is not None:
        tuning["max-concurrency"] = payload["max_concurrency"]
    if payload.get("max_context") is not None:
        tuning["max-context"] = payload["max_context"]
    if payload.get("disk_kv_gib") is not None:
        dg = payload["disk_kv_gib"]
        if isinstance(dg, bool) or not isinstance(dg, int) or dg < 0:
            raise PresetError("invalid_preset_schema", "disk_kv_gib 必须为非负整数", http=400)
        tuning["disk-kv-gib"] = dg
        if dg == 0:
            tuning.pop("disk-kv-path", None)
            tuning.pop("disk-kv-restore", None)
            tuning.pop("disk-kv-async", None)
        else:
            tuning.setdefault("disk-kv-path", "/cache/spill")
            tuning.setdefault("disk-kv-restore", True)
            tuning.setdefault("disk-kv-async", True)

    issues = validate_tuning_dict(tuning, mrec, cat, require_long_context=True)
    if issues:
        first = issues[0]
        raise PresetError(
            first["code"], first["message"],
            http=int(first.get("http", 400)), exit_code=2,
            extra={"issues": issues},
        )

    full_id = f"custom:{mid}/{name}"
    display_name = str(payload.get("display_name") or "").strip() or f"{mrec.get('display_name', mid)} · {name}"
    if _CONTROL_OR_NEWLINE_RE.search(display_name):
        raise PresetError("invalid_preset_schema", "display_name 含非法控制字符", http=400)

    record: dict[str, Any] = {
        "schema_version": 1,
        "preset_id": full_id,
        "model_id": mid,
        "name": name,
        "custom": True,
        "base_preset_id": base_preset["preset_id"],
        "scenario": base_preset["scenario"],
        "display_name": display_name,
        "recommended": False,
        "tuning": tuning,
        "resources": copy.deepcopy(base_preset.get("resources") or {}),
        "atlasfabric": copy.deepcopy(base_preset.get("atlasfabric") or {}),
        "updated_at": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    # 先以虚拟自定义记录跑一次零副作用三层 RAM 规划核验（含零 Swap 拦截）
    temp_cat = copy.deepcopy(cat)
    temp_cat["presets"].append(record)
    plan = plan_preset(
        full_id,
        catalog=temp_cat,
        host_ram_gib=payload.get("host_ram_gib"),
        gpu_vram_gib=payload.get("gpu_vram_gib"),
        disk_kv_gib=payload.get("disk_kv_gib"),
        host_hw=host_hw,
    )
    if plan["blocking_errors"]:
        first = plan["blocking_errors"][0]
        raise PresetError(
            first["code"], first["message"],
            http=int(first.get("http", 422)), exit_code=2,
            extra={"blocking_errors": plan["blocking_errors"], "plan": plan},
        )
    record["tuning"] = plan["tuning"]
    record["preset_fingerprint"] = preset_fingerprint(plan["tuning_ini"])

    _ensure_dir_0700_no_symlink(_custom_presets_root(root))
    target_path = _custom_preset_path(root, mid, name)
    write_tuning_conf_atomic(target_path, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    return 200, {"ok": True, "preset": record, "plan": plan, "path": str(target_path)}


def delete_custom_preset(root: Path, raw_id: str) -> tuple[int, dict[str, Any]]:
    """删除未被任何受管引擎引用的用户自定义模式预设（引用中返 409 preset_in_use）。"""
    mid, name = _parse_custom_id(raw_id)
    full_id = f"custom:{mid}/{name}"
    target_path = _custom_preset_path(root, mid, name)
    try:
        st = os.lstat(target_path)
    except FileNotFoundError:
        raise PresetError("unknown_preset_id", f"未找到自定义模式预设：{full_id}", http=404, exit_code=2)
    except OSError as exc:
        raise PresetError("symlink_target_rejected", f"无法核验自定义模式文件：{exc}", http=400) from exc
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise PresetError("symlink_target_rejected", f"拒绝删除符号链接或非常规文件：{target_path}", http=400)

    # 检查 engines.json 是否正在引用该自定义模式
    engines_map = config.read_engines(root)["engines"]
    used_by: list[str] = []
    for eid, sp in sorted(engines_map.items()):
        if not isinstance(sp, dict):
            continue
        pm = sp.get("preset_meta") if isinstance(sp.get("preset_meta"), dict) else {}
        if pm.get("active_preset_id") == full_id or pm.get("preset_id") == full_id:
            used_by.append(eid)
    if used_by:
        raise PresetError(
            "preset_in_use",
            f"自定义模式 {full_id} 正被受管引擎 {used_by} 引用，请先切换引擎模式后再删除",
            http=409,
            exit_code=4,
            extra={"engines": used_by},
        )
    target_path.unlink()
    return 200, {"ok": True, "deleted": full_id}


class PresetError(Exception):
    """典配操作结构化错误（统一映射 CLI 退出码与 HTTP 状态码）。"""

    def __init__(self, code: str, message: str, *, http: int = 400,
                 exit_code: int = 2, extra: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http = http
        self.exit_code = exit_code
        self.extra = dict(extra or {})

    def to_payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {"error": self.code, "message": self.message}
        out.update(self.extra)
        return out


def _no_duplicate_pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise PresetError(
                "invalid_preset_schema",
                f"JSON 包含重复键：{k!r}",
                http=400,
                exit_code=2,
            )
        out[k] = v
    return out


def _parse_json_strict(text: str) -> Any:
    try:
        return json.loads(text, object_pairs_hook=_no_duplicate_pairs_hook)
    except PresetError:
        raise
    except (ValueError, TypeError) as exc:
        raise PresetError(
            "invalid_preset_schema",
            f"典配 JSON 解析失败：{exc}",
            http=400,
            exit_code=2,
        ) from exc


def load_catalog(catalog_path: Path | str | None = None, *,
                 validate: bool = True) -> dict[str, Any]:
    """加载并严格校验 AtlasInfer 内置或外部典配目录。"""
    src = Path(catalog_path) if catalog_path is not None else DEFAULT_CATALOG_PATH
    try:
        raw = src.read_text(encoding="utf-8")
    except OSError as exc:
        raise PresetError(
            "invalid_preset_schema",
            f"无法读取典配目录 {src}：{exc}",
            http=400,
            exit_code=1,
        ) from exc
    data = _parse_json_strict(raw)
    if not isinstance(data, dict):
        raise PresetError("invalid_preset_schema", "典配目录顶层必须为 JSON 对象")
    if validate:
        issues = validate_catalog(data)
        if issues:
            first = issues[0]
            raise PresetError(
                first["code"],
                first["message"],
                http=first.get("http", 400),
                exit_code=2,
                extra={"issues": issues},
            )
    return data


def _as_bool_or_none(v: Any) -> bool | None:
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        low = v.strip().lower()
        if low == "true":
            return True
        if low == "false":
            return False
    return None


def _as_int_or_none(v: Any) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, str) and re.fullmatch(r"-?\d+", v.strip()):
        return int(v.strip())
    return None


def parse_tuning_conf(text: str) -> dict[str, Any]:
    """严格解析 Layer-2 tuning.conf（key = value）；拒绝重复键、控制字符与非法行。"""
    if "\x00" in text:
        raise PresetError("invalid_preset_schema", "tuning.conf 含非法 NUL 字节")
    out: dict[str, Any] = {}
    for lineno, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if "=" not in line:
            raise PresetError(
                "invalid_preset_schema",
                f"tuning.conf 第 {lineno} 行缺少 '=' 分隔符",
            )
        k_raw, v_raw = line.split("=", 1)
        key = k_raw.strip()
        val_s = v_raw.strip()
        if not key or _CONTROL_OR_NEWLINE_RE.search(key) or _CONTROL_OR_NEWLINE_RE.search(val_s):
            raise PresetError(
                "invalid_preset_schema",
                f"tuning.conf 第 {lineno} 行含非法空白或控制字符",
            )
        if key in out:
            raise PresetError(
                "invalid_preset_schema",
                f"tuning.conf 存在重复键：{key}",
            )
        b = _as_bool_or_none(val_s)
        if b is not None:
            out[key] = b
        else:
            iv = _as_int_or_none(val_s)
            out[key] = iv if iv is not None else val_s
    return out


def validate_tuning_dict(
    tuning: dict[str, Any],
    model_rec: dict[str, Any],
    catalog: dict[str, Any],
    *,
    require_long_context: bool = True,
) -> list[dict[str, Any]]:
    """按配置规范校验单个 tuning 字典（白名单、黑名单、模型能力互斥、prefill-chunk 与长上下文）。"""
    issues: list[dict[str, Any]] = []
    if not isinstance(tuning, dict):
        return [{"code": "invalid_preset_schema", "http": 400, "message": "tuning 必须为对象"}]

    allowed = set(catalog.get("allowed_tuning_keys") or [])
    forbidden = set(catalog.get("forbidden_keys") or [])
    min_ctx = catalog.get("min_builtin_context_tokens", DEFAULT_MIN_BUILTIN_CONTEXT)
    caps = model_rec.get("capabilities") if isinstance(model_rec.get("capabilities"), dict) else {}

    for k, v in tuning.items():
        if not isinstance(k, str) or not k or _CONTROL_OR_NEWLINE_RE.search(k):
            issues.append({"code": "invalid_preset_schema", "http": 400,
                           "message": f"tuning 键非法：{k!r}"})
            continue
        if isinstance(v, str) and _CONTROL_OR_NEWLINE_RE.search(v):
            issues.append({"code": "invalid_preset_schema", "http": 400,
                           "message": f"tuning.{k} 含非法换行或控制字符"})
            continue
        if k in forbidden:
            issues.append({"code": "forbidden_tuning_key", "http": 400,
                           "message": f"Layer-2 tuning 禁止设置受管保留键：{k}"})
            continue
        if allowed and k not in allowed:
            issues.append({"code": "unknown_tuning_key", "http": 400,
                           "message": f"tuning 包含未登记白名单键：{k}"})

    # 长上下文硬检（256K / 512K / 1M，零短序列）
    if "max-context" in tuning:
        mc = _as_int_or_none(tuning["max-context"])
        if mc is None or mc <= 0:
            issues.append({"code": "invalid_preset_schema", "http": 400,
                           "message": "max-context 必须为正整数"})
        elif require_long_context and isinstance(min_ctx, int) and mc < min_ctx:
            issues.append({"code": "invalid_preset_schema", "http": 400,
                           "message": f"内置典配强制长上下文 max-context >= {min_ctx}（实得 {mc}）"})

    # prefill-chunk 须 >= 128 且为 128 倍数
    if "prefill-chunk" in tuning:
        pc = _as_int_or_none(tuning["prefill-chunk"])
        if pc is None or pc < DEFAULT_PREFILL_CHUNK_MULTIPLE or pc % DEFAULT_PREFILL_CHUNK_MULTIPLE != 0:
            issues.append({"code": "invalid_preset_schema", "http": 400,
                           "message": f"prefill-chunk 须为 >=128 且 128 的倍数（实得 {tuning['prefill-chunk']!r}）"})

    # 分模型能力互斥校验矩阵
    if "kv-page-budget" in tuning and not caps.get("supports_kv_page_budget", False):
        issues.append({"code": "unsupported_model_capability", "http": 422,
                       "message": "目标模型不支持 kv-page-budget（CUDA VMM 池化）"})
    if "kv-resident" in tuning and not caps.get("supports_kv_resident_streaming", False):
        issues.append({"code": "unsupported_model_capability", "http": 422,
                       "message": "目标模型不支持 kv-resident（主机流式稀疏 KV）"})
    if "qsa-indexer-dtype" in tuning and not caps.get("supports_qsa_indexer_dtype", False):
        issues.append({"code": "unsupported_model_capability", "http": 422,
                       "message": "目标模型不支持 qsa-indexer-dtype"})
    if "qwen4-fixed-rows" in tuning and not caps.get("supports_qwen4_fixed_rows", False):
        issues.append({"code": "unsupported_model_capability", "http": 422,
                       "message": "目标模型不支持 qwen4-fixed-rows"})
    if "nvfp4-w4a16" in tuning and not caps.get("supports_nvfp4_w4a16", False):
        issues.append({"code": "unsupported_model_capability", "http": 422,
                       "message": "目标模型不支持 nvfp4-w4a16"})

    # Muse DFlash2 并发硬校验：BS > dflash2_max_concurrency 须显式 spec = none
    dflash_max = caps.get("dflash2_max_concurrency")
    bs = _as_int_or_none(tuning.get("max-concurrency"))
    if "max-concurrency" in tuning and (bs is None or bs <= 0):
        issues.append({"code": "invalid_preset_schema", "http": 400,
                       "message": "max-concurrency 必须为正整数"})
    if (caps.get("supports_dflash2") and isinstance(dflash_max, int)
            and bs is not None and bs > dflash_max):
        spec_val = str(tuning.get("spec", "")).strip().lower()
        if spec_val != "none":
            issues.append({
                "code": "unsupported_model_capability",
                "http": 422,
                "message": f"并发 max-concurrency={bs} 超过 DFlash2 上限 {dflash_max}，必须显式设置 spec=none",
            })

    # kv-dtype 已认证集合校验
    if "kv-dtype" in tuning:
        certified = set(caps.get("certified_kv_dtypes") or [])
        kvd = str(tuning["kv-dtype"]).strip()
        if certified and kvd not in certified:
            issues.append({
                "code": "uncertified_kv_dtype",
                "http": 422,
                "message": f"kv-dtype={kvd!r} 不在目标模型已认证集合 {sorted(certified)} 内",
            })

    return issues


def validate_catalog(catalog: dict[str, Any]) -> list[dict[str, Any]]:
    """全量校验典配目录结构、分模型独立场景与每档 tuning 约束。"""
    issues: list[dict[str, Any]] = []
    if catalog.get("schema_version") != 1:
        issues.append({"code": "invalid_preset_schema", "http": 400,
                       "message": f"不支持的 schema_version：{catalog.get('schema_version')!r}（仅支持 1）"})
        return issues
    min_ctx = catalog.get("min_builtin_context_tokens")
    if isinstance(min_ctx, bool) or not isinstance(min_ctx, int) or min_ctx < DEFAULT_MIN_BUILTIN_CONTEXT:
        issues.append({"code": "invalid_preset_schema", "http": 400,
                       "message": f"min_builtin_context_tokens 必须为 >={DEFAULT_MIN_BUILTIN_CONTEXT} 的整数"})
    models = catalog.get("models")
    presets = catalog.get("presets")
    if not isinstance(models, dict) or not models:
        issues.append({"code": "invalid_preset_schema", "http": 400, "message": "models 必须为非空对象"})
        return issues
    if not isinstance(presets, list) or not presets:
        issues.append({"code": "invalid_preset_schema", "http": 400, "message": "presets 必须为非空数组"})
        return issues

    seen_ids: set[str] = set()
    for p in presets:
        if not isinstance(p, dict):
            issues.append({"code": "invalid_preset_schema", "http": 400, "message": "preset 条目必须为对象"})
            continue
        pid = p.get("preset_id")
        mid = p.get("model_id")
        scen = p.get("scenario")
        if not isinstance(pid, str) or not pid or pid in seen_ids:
            issues.append({"code": "invalid_preset_schema", "http": 400,
                           "message": f"preset_id 缺失或重复：{pid!r}"})
            continue
        seen_ids.add(pid)
        if not isinstance(mid, str) or mid not in models:
            issues.append({"code": "invalid_preset_schema", "http": 400,
                           "message": f"preset {pid} 引用了未知 model_id：{mid!r}"})
            continue
        mrec = models[mid]
        scenarios = mrec.get("scenarios") if isinstance(mrec, dict) else None
        if not isinstance(scenarios, dict) or not isinstance(scen, str) or scen not in scenarios:
            issues.append({
                "code": "unknown_model_scenario",
                "http": 400,
                "message": f"preset {pid} 引用的 scenario={scen!r} 不属于模型 {mid} 的独立 scenarios 表",
            })
            continue
        tuning = p.get("tuning")
        if not isinstance(tuning, dict) or "max-context" not in tuning:
            issues.append({"code": "invalid_preset_schema", "http": 400,
                           "message": f"preset {pid} 缺少 tuning 或 tuning.max-context"})
            continue
        for item in validate_tuning_dict(tuning, mrec, catalog, require_long_context=True):
            issues.append({**item, "preset_id": pid})
    return issues


def resolve_preset(preset_id_or_model: str, *, catalog: dict[str, Any] | None = None,
                   root: Path | None = None
                   ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """按内置 preset_id、custom:<model_id>/<name> 或 model_id 解析 (preset, model_rec, catalog)。"""
    cat = catalog if catalog is not None else load_catalog()
    key = (preset_id_or_model or "").strip()
    if not key:
        raise PresetError("unknown_preset_id", "preset_id 不能为空", http=404, exit_code=2)
    models = cat["models"]
    presets_by_id = {p["preset_id"]: p for p in cat["presets"]}
    if key in presets_by_id:
        p = presets_by_id[key]
        return copy.deepcopy(p), copy.deepcopy(models[p["model_id"]]), cat
    if key.startswith("custom:") and root is not None:
        mid, cname = _parse_custom_id(key)
        pfile = _custom_preset_path(root, mid, cname)
        try:
            st = os.lstat(pfile)
            if not stat.S_ISLNK(st.st_mode) and stat.S_ISREG(st.st_mode):
                rec = json.loads(pfile.read_text(encoding="utf-8"))
                if isinstance(rec, dict) and rec.get("model_id") in models:
                    return copy.deepcopy(rec), copy.deepcopy(models[rec["model_id"]]), cat
        except (OSError, ValueError):
            pass
    if key in models:
        mrec = models[key]
        default_pid = mrec.get("default_preset_id")
        if isinstance(default_pid, str) and default_pid in presets_by_id:
            return copy.deepcopy(presets_by_id[default_pid]), copy.deepcopy(mrec), cat
    raise PresetError(
        "unknown_preset_id",
        f"未找到典配或模型：{key}",
        http=404,
        exit_code=2,
    )


def list_presets(*, adapter: str | None = None, model_id: str | None = None,
                 catalog: dict[str, Any] | None = None,
                 root: Path | None = None) -> dict[str, Any]:
    """列出分模型典配目录（含内置典配与可选 root 下的用户自定义模式预设）。"""
    cat = catalog if catalog is not None else load_catalog()
    models_out: dict[str, Any] = {}
    presets_out: list[dict[str, Any]] = []
    for p in cat["presets"]:
        af = p.get("atlasfabric") or {}
        if adapter and af.get("managed_adapter") != adapter:
            continue
        if model_id and p.get("model_id") != model_id:
            continue
        presets_out.append(copy.deepcopy(p))
        mid = p["model_id"]
        if mid not in models_out and mid in cat["models"]:
            models_out[mid] = copy.deepcopy(cat["models"][mid])
    custom_out = list_custom_presets(root, model_id=model_id) if root is not None else []
    if adapter:
        custom_out = [c for c in custom_out if (c.get("atlasfabric") or {}).get("managed_adapter", "atlasinfer") == adapter]
    return {
        "schema_version": cat["schema_version"],
        "catalog_id": cat.get("catalog_id"),
        "engine_version": cat.get("engine_version"),
        "default_image": cat.get("default_image"),
        "certified_hardware": cat.get("certified_hardware"),
        "workload_focus": cat.get("workload_focus"),
        "min_builtin_context_tokens": cat.get("min_builtin_context_tokens", DEFAULT_MIN_BUILTIN_CONTEXT),
        "ram_sizing_policy": copy.deepcopy(cat.get("ram_sizing_policy") or {}),
        "models": models_out,
        "presets": presets_out,
        "custom_presets": custom_out,
    }


def get_preset_detail(preset_id_or_model: str, *, catalog: dict[str, Any] | None = None,
                      root: Path | None = None) -> dict[str, Any]:
    """获取单个典配详情及所属模型独立场景/能力声明。"""
    preset, model_rec, cat = resolve_preset(preset_id_or_model, catalog=catalog, root=root)
    scen_id = preset["scenario"]
    scen_info = (model_rec.get("scenarios") or {}).get(scen_id)
    return {
        "schema_version": cat["schema_version"],
        "engine_version": cat.get("engine_version"),
        "default_image": cat.get("default_image"),
        "preset": preset,
        "model": model_rec,
        "scenario_info": copy.deepcopy(scen_info) if isinstance(scen_info, dict) else None,
        "ram_sizing_policy": copy.deepcopy(cat.get("ram_sizing_policy") or {}),
    }


# ---------- 宿主机物理内存与 GPU 事实探测（只读、绝不外抛） ----------

def detect_host_memory_mib() -> int | None:
    """跨平台只读探测宿主机物理内存总量（MiB）。"""
    try:
        meminfo = Path("/proc/meminfo")
        if meminfo.is_file():
            for line in meminfo.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("MemTotal:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        return int(parts[1]) // 1024
    except OSError:
        pass
    if sys.platform == "darwin":
        try:
            proc = subprocess.run(
                ["sysctl", "-n", "hw.memsize"],
                capture_output=True, text=True, timeout=3.0,
            )
            if proc.returncode == 0 and proc.stdout.strip().isdigit():
                return int(proc.stdout.strip()) // (1024 * 1024)
        except Exception:  # noqa: BLE001
            pass
    try:
        if hasattr(os, "sysconf"):
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            if isinstance(pages, int) and isinstance(page_size, int) and pages > 0 and page_size > 0:
                return (pages * page_size) // (1024 * 1024)
    except (ValueError, OSError):
        pass
    return None


def detect_host_hardware() -> dict[str, Any]:
    """融合 device.host_facts() 与宿主机 RAM 探测，返回只读硬件摘要。"""
    ram_mib = detect_host_memory_mib()
    facts = device.host_facts()
    profile = facts.get("profile") if isinstance(facts.get("profile"), dict) else {}
    gpus = profile.get("gpus") if isinstance(profile.get("gpus"), list) else []
    gpu_vram_mib: int | None = None
    gpu_name: str | None = None
    if gpus and isinstance(gpus[0], dict):
        t = gpus[0].get("total_mb")
        if isinstance(t, int) and t > 0:
            gpu_vram_mib = t
        n = gpus[0].get("name")
        if isinstance(n, str) and n:
            gpu_name = n
    return {
        "host_ram_mib": ram_mib,
        "gpu_vram_mib": gpu_vram_mib,
        "gpu_name": gpu_name,
        "gpu_present": bool(facts.get("gpu_present")),
        "gpu_signal": facts.get("gpu_signal", "unknown"),
    }


def render_tuning_conf(tuning: dict[str, Any], *, header_comment: str | None = None) -> str:
    """渲染 Layer-2 tuning.conf（稳定顺序、零控制字符）。"""
    lines: list[str] = []
    if header_comment:
        for hl in header_comment.splitlines():
            clean_hl = _CONTROL_OR_NEWLINE_RE.sub("", hl)
            lines.append(f"# {clean_hl}")
    for k, v in tuning.items():
        if isinstance(v, bool):
            val_s = "true" if v else "false"
        else:
            val_s = str(v)
        if _CONTROL_OR_NEWLINE_RE.search(str(k)) or _CONTROL_OR_NEWLINE_RE.search(val_s):
            raise PresetError("invalid_preset_schema", f"tuning.{k} 含非法控制字符")
        lines.append(f"{k} = {val_s}")
    return "\n".join(lines) + "\n"


def plan_preset(
    preset_id_or_model: str,
    *,
    catalog: dict[str, Any] | None = None,
    root: Path | None = None,
    host_ram_gib: float | int | None = None,
    gpu_vram_gib: float | int | None = None,
    disk_kv_gib: int | None = None,
    max_concurrency: int | None = None,
    max_context: int | None = None,
    host_hw: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """零副作用只读三层内存（VRAM : RAM : SSD）与 tuning 规划。"""
    preset, model_rec, cat = resolve_preset(preset_id_or_model, catalog=catalog, root=root)
    policy = cat.get("ram_sizing_policy") or {}
    ram_os_desktop = int(policy.get("ram_os_desktop_mib", 12288))
    ram_headroom = int(policy.get("ram_runtime_headroom_mib", 4096))
    safety_factor = float(policy.get("safety_factor", 0.85))
    step_mib = int(policy.get("step_mib", 1024))
    min_hot = int(policy.get("min_host_cache_mib", 2048))

    scen_id = preset["scenario"]
    scen_info = (model_rec.get("scenarios") or {}).get(scen_id)
    if not isinstance(scen_info, dict):
        raise PresetError(
            "unknown_model_scenario",
            f"典配 {preset['preset_id']} 引用的场景 {scen_id!r} 不在模型 {preset['model_id']} 的独立场景表中",
            http=400,
        )

    res_meta = preset.get("resources") or {}
    vram_kv_mib = int(res_meta.get("vram_kv_mib", 6144))
    ram_streamed_kv_mib = int(res_meta.get("ram_streamed_kv_mib", 0))
    max_hot = int(res_meta.get("max_host_cache_mib", 32768))
    min_vram_gib = int(res_meta.get("min_vram_gib", 32))
    mult = float(scen_info.get("vram_kv_multiplier", 2.0))

    hw = host_hw if host_hw is not None else detect_host_hardware()
    warnings: list[dict[str, Any]] = []
    blocking_errors: list[dict[str, Any]] = []

    # 1) 解析宿主机 RAM（MiB）
    ram_source = "explicit"
    if host_ram_gib is not None:
        if isinstance(host_ram_gib, bool) or not isinstance(host_ram_gib, (int, float)) or host_ram_gib <= 0:
            raise PresetError("invalid_preset_schema", "host_ram_gib 必须为正数", http=400)
        ram_total_mib = int(round(float(host_ram_gib) * 1024))
    elif isinstance(hw.get("host_ram_mib"), int) and hw["host_ram_mib"] > 0:
        ram_total_mib = hw["host_ram_mib"]
        ram_source = "detected"
    else:
        ram_total_mib = int(res_meta.get("recommended_host_ram_gib", 64)) * 1024
        ram_source = "assumed_recommended"
        warnings.append({
            "code": "host_ram_unverified",
            "message": "未能探测宿主机物理内存，暂按典配推荐值估算，建议显式传入 host_ram_gib",
        })

    # 2) 解析 GPU VRAM（MiB）
    vram_source = "explicit"
    gpu_vram_mib: int | None = None
    if gpu_vram_gib is not None:
        if isinstance(gpu_vram_gib, bool) or not isinstance(gpu_vram_gib, (int, float)) or gpu_vram_gib <= 0:
            raise PresetError("invalid_preset_schema", "gpu_vram_gib 必须为正数", http=400)
        gpu_vram_mib = int(round(float(gpu_vram_gib) * 1024))
        if float(gpu_vram_gib) < float(min_vram_gib):
            blocking_errors.append({
                "code": "insufficient_gpu_vram",
                "http": 422,
                "message": f"目标 GPU 显存 {gpu_vram_gib} GiB 低于典配最低要求 {min_vram_gib} GiB",
            })
    elif isinstance(hw.get("gpu_vram_mib"), int) and hw["gpu_vram_mib"] > 0:
        gpu_vram_mib = hw["gpu_vram_mib"]
        vram_source = "detected"
        # 实机 32 GB 卡（如 RTX 5090 D 实报 32607 MiB）按 1000 MiB/GiB 下界容忍驱动保留区，
        # 24 GB 卡（24576 MiB）仍严格拦阻 (< 32000 MiB)。
        if gpu_vram_mib < min_vram_gib * 1000:
            blocking_errors.append({
                "code": "insufficient_gpu_vram",
                "http": 422,
                "message": f"检测到 GPU 显存 {gpu_vram_mib} MiB 低于典配最低要求 {min_vram_gib} GiB",
            })
    else:
        vram_source = "unavailable"
        warnings.append({
            "code": "gpu_vram_unverified",
            "message": f"本机未检测到 NVIDIA GPU 显存信息，该典配需至少 {min_vram_gib} GiB VRAM",
        })

    # 3) 三层内存公式（preset-config-spec.md §3）
    avail_for_hot = ram_total_mib - ram_os_desktop - ram_streamed_kv_mib - ram_headroom
    safe_ceiling_mib = int(math.floor((avail_for_hot * safety_factor) / step_mib) * step_mib)
    workload_demand_mib = max(min_hot, int(math.floor((vram_kv_mib * mult) / step_mib) * step_mib))

    if safe_ceiling_mib < min_hot:
        blocking_errors.append({
            "code": "insufficient_host_ram",
            "http": 422,
            "message": (
                f"宿主机内存 {ram_total_mib} MiB 扣除系统({ram_os_desktop} MiB)+"
                f"流式 KV({ram_streamed_kv_mib} MiB)+裕度({ram_headroom} MiB) 后"
                f"安全热缓存上限仅 {safe_ceiling_mib} MiB (< {min_hot} MiB)，拒绝以保护零 Swap 不变量"
            ),
        })
        hot_kv_mib = 0
    else:
        hot_kv_mib = max(min_hot, min(min(safe_ceiling_mib, workload_demand_mib), max_hot))
        if safe_ceiling_mib < workload_demand_mib:
            warnings.append({
                "code": "ram_ceiling_clamped",
                "message": (
                    f"热 KV RAM 由工作负载需求 {workload_demand_mib} MiB "
                    f"收紧至零 Swap 安全上限 {hot_kv_mib} MiB"
                ),
            })

    # 4) 组装最终 tuning 并覆盖可选参数
    tuning = copy.deepcopy(preset["tuning"])
    if hot_kv_mib > 0:
        tuning["host-cache-mib"] = hot_kv_mib

    eff_disk_gib = int(tuning.get("disk-kv-gib", res_meta.get("recommended_disk_kv_gib", 64)))
    if disk_kv_gib is not None:
        if isinstance(disk_kv_gib, bool) or not isinstance(disk_kv_gib, int) or disk_kv_gib < 0:
            raise PresetError("invalid_preset_schema", "disk_kv_gib 必须为非负整数", http=400)
        eff_disk_gib = disk_kv_gib
        tuning["disk-kv-gib"] = eff_disk_gib
        if eff_disk_gib == 0:
            tuning.pop("disk-kv-path", None)
            tuning.pop("disk-kv-restore", None)
            tuning.pop("disk-kv-async", None)
        else:
            tuning.setdefault("disk-kv-path", "/cache/spill")
            tuning.setdefault("disk-kv-restore", True)
            tuning.setdefault("disk-kv-async", True)

    if max_concurrency is not None:
        if isinstance(max_concurrency, bool) or not isinstance(max_concurrency, int) or max_concurrency <= 0:
            raise PresetError("invalid_preset_schema", "max_concurrency 必须为正整数", http=400)
        tuning["max-concurrency"] = max_concurrency

    if max_context is not None:
        if isinstance(max_context, bool) or not isinstance(max_context, int) or max_context <= 0:
            raise PresetError("invalid_preset_schema", "max_context 必须为正整数", http=400)
        tuning["max-context"] = max_context

    # 校验最终 tuning（覆盖后依然强制遵守模型能力互斥与长上下文约束）
    tuning_issues = validate_tuning_dict(tuning, model_rec, cat, require_long_context=True)
    blocking_errors.extend(tuning_issues)

    if model_rec.get("external_ple_required"):
        warnings.append({
            "code": "external_ple_required",
            "message": (
                f"该模型需要同目录外置 BF16 PLE 文件："
                f"{model_rec.get('external_ple_filename', '(见模型目录)')}"
            ),
        })

    header = (
        f"AtlasFabric managed tuning.conf | preset={preset['preset_id']} "
        f"| scenario={scen_id} | engine_version={cat.get('engine_version', '0.2.27')}"
    )
    tuning_ini = render_tuning_conf(tuning, header_comment=header)

    return {
        "ok": len(blocking_errors) == 0,
        "preset_id": preset["preset_id"],
        "model_id": preset["model_id"],
        "scenario": scen_id,
        "scenario_info": copy.deepcopy(scen_info),
        "display_name": preset.get("display_name"),
        "recommended": bool(preset.get("recommended")),
        "engine_version": cat.get("engine_version"),
        "default_image": cat.get("default_image"),
        "tuning": tuning,
        "tuning_ini": tuning_ini,
        "preset_fingerprint": preset_fingerprint(tuning_ini),
        "resources": {
            "min_vram_gib": min_vram_gib,
            "estimated_vram_mib": res_meta.get("estimated_vram_mib"),
            "vram_free_mib": res_meta.get("vram_free_mib"),
            "vram_kv_mib": vram_kv_mib,
            "ram_streamed_kv_mib": ram_streamed_kv_mib,
            "ram_safe_ceiling_mib": safe_ceiling_mib,
            "ram_workload_demand_mib": workload_demand_mib,
            "ram_hot_kv_mib": hot_kv_mib,
            "disk_kv_gib": eff_disk_gib,
            "kv_pool_tokens": res_meta.get("kv_pool_tokens"),
            "host_ram_mib": ram_total_mib,
            "host_ram_source": ram_source,
            "gpu_vram_mib": gpu_vram_mib,
            "gpu_vram_source": vram_source,
            "gpu_name": hw.get("gpu_name"),
        },
        "warnings": warnings,
        "blocking_errors": blocking_errors,
    }


# ---------- 安全落盘与路径校验 ----------

def managed_tuning_conf_path(root: Path, engine_id: str) -> Path:
    if not isinstance(engine_id, str) or not _ENGINE_ID_RE.fullmatch(engine_id):
        raise PresetError("invalid_preset_schema", f"engine_id 非法：{engine_id!r}", http=400)
    return Path(root) / "presets" / "engines" / f"{engine_id}.conf"


def _ensure_dir_0700_no_symlink(path: Path) -> None:
    """逐级校验目标目录链无符号链接并设为 0700。"""
    p = Path(path)
    if p.is_symlink():
        raise PresetError("symlink_target_rejected", f"拒绝符号链接目录：{p}", http=400)
    p.mkdir(parents=True, exist_ok=True, mode=0o700)
    st = os.lstat(p)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise PresetError("symlink_target_rejected", f"目录身份校验失败：{p}", http=400)
    try:
        os.chmod(p, 0o700)
    except OSError:
        pass


def write_tuning_conf_atomic(path: Path, content: str) -> Path:
    """O_NOFOLLOW + fsync + os.replace + lstat 0600 原子写 tuning.conf（REQ-AF-PRESET-04）。"""
    target = Path(path)
    parent = target.parent
    # 检查父链末两级是否为符号链接，并确保目录 0700
    if parent.exists() and parent.is_symlink():
        raise PresetError("symlink_target_rejected", f"目标父目录为符号链接：{parent}", http=400)
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if parent.is_symlink():
        raise PresetError("symlink_target_rejected", f"目标父目录为符号链接：{parent}", http=400)
    try:
        os.chmod(parent, 0o700)
    except OSError:
        pass

    if target.exists() or target.is_symlink():
        try:
            st = os.lstat(target)
        except OSError as exc:
            raise PresetError("symlink_target_rejected", f"无法核验目标文件：{exc}", http=400) from exc
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise PresetError(
                "symlink_target_rejected",
                f"目标 tuning.conf 为符号链接或非常规文件：{target}",
                http=400,
            )

    tmp = parent / f".{target.name}.{os.getpid()}.tmp"
    try:
        if tmp.exists() or tmp.is_symlink():
            tmp.unlink()
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(str(tmp), flags, 0o600)
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
                fh.flush()
                os.fsync(fh.fileno())
        except Exception:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        os.replace(str(tmp), str(target))
        if sys.platform == "win32":
            from . import win_platform
            win_platform.restrict_path_acl(target)
        else:
            st2 = os.lstat(target)
            if stat.S_ISLNK(st2.st_mode) or not stat.S_ISREG(st2.st_mode):
                raise PresetError("symlink_target_rejected", f"写后文件身份异常：{target}", http=400)
            if stat.S_IMODE(st2.st_mode) != 0o600:
                os.chmod(target, 0o600)
                st2 = os.lstat(target)
                if stat.S_IMODE(st2.st_mode) != 0o600:
                    raise PresetError("symlink_target_rejected", f"tuning.conf 权限非 0600：{target}", http=400)
    except PresetError:
        raise
    except OSError as exc:
        raise PresetError("symlink_target_rejected", f"原子写入 tuning.conf 失败：{exc}", http=400) from exc
    return target


def cleanup_managed_tuning_conf(root: Path, engine_id: str) -> bool:
    """引擎移除时幂等清理受管 <root>/presets/engines/<engine_id>.conf（不跟随符号链接）。"""
    if not isinstance(engine_id, str) or not _ENGINE_ID_RE.fullmatch(engine_id):
        return False
    p = Path(root) / "presets" / "engines" / f"{engine_id}.conf"
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return False
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return False
    try:
        p.unlink()
        return True
    except OSError:
        return False


def _paths_nested(a: Path, b: Path) -> bool:
    ra = Path(os.path.realpath(str(a)))
    rb = Path(os.path.realpath(str(b)))
    return ra == rb or ra in rb.parents or rb in ra.parents


def _validate_cache_and_model_paths(model_path: str, cache_dir: str,
                                    *, model_sha256: str | None = None) -> tuple[str, str]:
    if not isinstance(model_path, str) or not os.path.isabs(model_path):
        raise PresetError("invalid_preset_schema", "model_path 必须为绝对路径", http=400)
    if not isinstance(cache_dir, str) or not os.path.isabs(cache_dir):
        raise PresetError("invalid_preset_schema", "cache_dir 必须为绝对路径", http=400)
    mp = Path(model_path)
    cp = Path(cache_dir)
    if mp.is_symlink():
        raise PresetError("symlink_target_rejected", f"model_path 拒绝符号链接：{model_path}", http=400)
    if not mp.is_file():
        raise PresetError("invalid_preset_schema", f"model_path 文件不存在或非常规文件：{model_path}", http=422)
    if cp.is_symlink():
        raise PresetError("symlink_target_rejected", f"cache_dir 拒绝符号链接：{cache_dir}", http=400)
    # REQ-AF-PRESET-05：持久化 /cache 不得与模型文件或其所在模型目录存在嵌套关系
    if _paths_nested(cp, mp) or _paths_nested(cp, mp.parent):
        raise PresetError(
            "cache_dir_nested_with_model",
            f"持久化缓存目录 {cache_dir} 与只读模型目录 {mp.parent} 存在嵌套关系，拒绝以防污染模型权重",
            http=422,
        )
    if model_sha256 is not None:
        if not isinstance(model_sha256, str) or not readiness._SHA256_RE.fullmatch(model_sha256.strip()):
            raise PresetError("invalid_preset_schema", "model_sha256 必须为 64 位 hex 字符串", http=400)
        chk = readiness.verify_asset_sha256(model_path, model_sha256.strip(), reject_symlink=True)
        if not chk.get("ok"):
            raise PresetError(
                "invalid_preset_schema",
                f"模型资产 SHA-256 校验失败：{chk.get('reason')}",
                http=422,
            )
    return str(mp), str(cp)


def _normalize_device_spec(raw_dev: Any) -> dict[str, Any]:
    if isinstance(raw_dev, dict):
        if isinstance(raw_dev.get("uuid"), str) and raw_dev["uuid"].strip():
            return {"uuid": raw_dev["uuid"].strip()}
        if isinstance(raw_dev.get("index"), int) and not isinstance(raw_dev.get("index"), bool) and raw_dev["index"] >= 0:
            return {"index": raw_dev["index"]}
    elif isinstance(raw_dev, str) and raw_dev.strip():
        s = raw_dev.strip()
        if s.isdigit():
            return {"index": int(s)}
        return {"uuid": s}
    elif isinstance(raw_dev, int) and not isinstance(raw_dev, bool) and raw_dev >= 0:
        return {"index": raw_dev}
    raise PresetError(
        "invalid_preset_schema",
        "device 必须为 GPU UUID 字符串、非负索引或 {\"uuid\"|\"index\": ...} 对象",
        http=400,
    )


def _build_engine_spec(
    *,
    plan: dict[str, Any],
    preset: dict[str, Any],
    model_path: str,
    model_sha256: str | None,
    cache_dir: str,
    tuning_path: Path,
    device_spec: dict[str, Any],
    port: int,
    admin_port: int,
    image: str | None,
) -> dict[str, Any]:
    af = preset.get("atlasfabric") or {}
    tuning = plan["tuning"]
    eff_image = (image or "").strip() or plan.get("default_image") or "atlasinfer:0.2.27-sm120a"
    max_ctx = int(tuning.get("max-context", 524288))
    batch_sz = int(tuning.get("prefill-chunk") or 1024)
    model_asset: dict[str, Any] = {"path": model_path}
    if model_sha256:
        model_asset["sha256"] = model_sha256.strip().lower()
    volumes: list[dict[str, Any]] = [
        {
            "host": str(tuning_path),
            "container": af.get("tuning_mount_target", "/run/atlasinfer/tuning.conf"),
            "ro": True,
        }
    ]
    if int(plan["resources"].get("disk_kv_gib", 0)) > 0:
        volumes.append({
            "host": cache_dir,
            "container": af.get("cache_mount_target", "/cache"),
            "ro": False,
        })
    occ = copy.deepcopy(af.get("default_occupancy_policy") or {
        "allow_desktop_gui": True,
        "max_desktop_process_mib": 2048,
    })
    return {
        "type": "docker",
        "managed_adapter": af.get("managed_adapter", "atlasinfer"),
        "image": eff_image,
        "pull_policy": af.get("pull_policy", "never"),
        "gpu_role": af.get("gpu_role", "exclusive"),
        "task": "llm",
        "device": device_spec,
        "occupancy_policy": occ,
        "models": [preset["model_id"]],
        "port": port,
        "container_port": int(af.get("container_port", 8080)),
        "admin_port": admin_port,
        "admin_container_port": int(af.get("admin_container_port", 8081)),
        "health_url": af.get("health_url", "/readyz"),
        "ready_timeout": 180,
        "openai_native": bool(af.get("openai_native", True)),
        "anthropic_native": bool(af.get("anthropic_native", True)),
        "verify_served_model": bool(af.get("verify_served_model", True)),
        "params": {"ctx_size": max_ctx, "batch_size": max(1, batch_sz)},
        "assets": {"model": model_asset},
        "volumes": volumes,
        "env": {
            "ATLASINFER_SECRET_CONFIG": af.get("tuning_mount_target", "/run/atlasinfer/tuning.conf"),
        },
        "preset_meta": {
            "preset_id": preset["preset_id"],
            "active_preset_id": preset["preset_id"],
            "last_verified_preset_id": None,
            "preset_fingerprint": preset_fingerprint(plan["tuning_ini"]),
            "scenario": preset["scenario"],
            "catalog_schema_version": 1,
            "engine_version": plan.get("engine_version") or "0.2.27",
        },
    }


def _validate_next_engines(root: Path, next_engines: dict[str, Any]) -> None:
    """复用 engine_handlers._validate_engines + K11 别名冲突 + fabric- 命名空间守卫。"""
    from . import engine_handlers
    issues = engine_handlers._validate_engines(next_engines)
    if issues:
        raise PresetError(
            "invalid_preset_schema",
            "；".join(issues),
            http=400,
            exit_code=2,
            extra={"issues": issues},
        )
    conflicts = engine_handlers._managed_alias_conflicts(root, next_engines)
    if conflicts:
        raise PresetError(
            "alias_conflict",
            "受管本地模型别名与现有池或远程模型冲突",
            http=409,
            exit_code=4,
            extra={"conflicts": conflicts},
        )
    ns_issues = config._fabric_namespace_conflicts(next_engines, "engine")
    if ns_issues:
        raise PresetError(
            "invalid_preset_schema",
            "；".join(ns_issues),
            http=400,
            exit_code=2,
            extra={"issues": ns_issues},
        )


def import_preset(
    root: Path,
    payload: dict[str, Any],
    *,
    catalog: dict[str, Any] | None = None,
    host_hw: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    """典配导入与引擎注册（支持 dry_run 零写盘预览与 CAS 原子应用）。"""
    if not isinstance(payload, dict):
        raise PresetError("invalid_preset_schema", "请求体必须为 JSON 对象", http=400)

    dry_run = bool(payload.get("dry_run", False))
    expected_revision = payload.get("expected_revision")
    if not dry_run:
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
            raise PresetError("invalid_preset_schema", "expected_revision 必须为整数", http=400)

    engine_id = payload.get("engine_id")
    if not isinstance(engine_id, str) or not _ENGINE_ID_RE.fullmatch(engine_id) or engine_id == "idle":
        raise PresetError("invalid_preset_schema", f"engine_id 非法：{engine_id!r}", http=400)

    preset_key = payload.get("preset_id") or payload.get("model_id")
    if not isinstance(preset_key, str) or not preset_key.strip():
        raise PresetError("invalid_preset_schema", "必须提供 preset_id（或 model_id）", http=400)

    preset, _, cat = resolve_preset(preset_key, catalog=catalog, root=root)

    port = payload.get("port")
    admin_port = payload.get("admin_port")
    for pname, pv in (("port", port), ("admin_port", admin_port)):
        if isinstance(pv, bool) or not isinstance(pv, int) or not (1024 <= pv <= 65535):
            raise PresetError("invalid_preset_schema", f"{pname} 必须为 1024..65535 整数", http=400)
    if port == admin_port:
        raise PresetError("invalid_preset_schema", "port 与 admin_port 不得相同", http=400)

    model_path, cache_dir = _validate_cache_and_model_paths(
        payload.get("model_path"),
        payload.get("cache_dir"),
        model_sha256=payload.get("model_sha256"),
    )
    device_spec = _normalize_device_spec(payload.get("device"))

    plan = plan_preset(
        preset["preset_id"],
        catalog=cat,
        root=root,
        host_ram_gib=payload.get("host_ram_gib"),
        gpu_vram_gib=payload.get("gpu_vram_gib"),
        disk_kv_gib=payload.get("disk_kv_gib"),
        max_concurrency=payload.get("max_concurrency"),
        max_context=payload.get("max_context"),
        host_hw=host_hw,
    )
    if plan["blocking_errors"]:
        first = plan["blocking_errors"][0]
        raise PresetError(
            first["code"],
            first["message"],
            http=int(first.get("http", 422)),
            exit_code=2,
            extra={"blocking_errors": plan["blocking_errors"], "plan": plan},
        )

    view = config.read_engines(root)
    cur_rev = view["revision"]
    engines_map = copy.deepcopy(view["engines"])
    overwrite = bool(payload.get("overwrite", False))
    if engine_id in engines_map and not overwrite:
        raise PresetError(
            "engine_id_occupied",
            f"engines.json 已存在 {engine_id}，如需覆盖请显式设置 overwrite=true",
            http=409,
            exit_code=5,
            extra={"current_revision": cur_rev},
        )

    tuning_path = managed_tuning_conf_path(root, engine_id)
    spec = _build_engine_spec(
        plan=plan,
        preset=preset,
        model_path=model_path,
        model_sha256=payload.get("model_sha256"),
        cache_dir=cache_dir,
        tuning_path=tuning_path,
        device_spec=device_spec,
        port=port,
        admin_port=admin_port,
        image=payload.get("image"),
    )
    engines_map[engine_id] = spec
    _validate_next_engines(root, engines_map)

    if dry_run:
        return 200, {
            "ok": True,
            "dry_run": True,
            "applied": False,
            "engine_id": engine_id,
            "preset_id": preset["preset_id"],
            "scenario": preset["scenario"],
            "current_revision": cur_rev,
            "tuning_path": str(tuning_path),
            "tuning_ini": plan["tuning_ini"],
            "spec": spec,
            "plan": plan,
        }

    # 应用前先核对 revision，避免 CAS 冲突时产生副作用写盘
    if expected_revision != cur_rev:
        raise PresetError(
            "revision_conflict",
            f"engines.json 版本已漂移（期望 {expected_revision}，当前 {cur_rev}）",
            http=409,
            exit_code=4,
            extra={"current_revision": cur_rev},
        )

    config._ensure_layout(root)
    if int(plan["resources"].get("disk_kv_gib", 0)) > 0:
        _ensure_dir_0700_no_symlink(Path(cache_dir))
    write_tuning_conf_atomic(tuning_path, plan["tuning_ini"])
    try:
        new_rev = config.write_engines(root, engines_map, expected_revision)
    except config.RevisionConflict as exc:
        raise PresetError(
            "revision_conflict",
            f"engines.json 并发写入冲突（当前 revision {exc.current_revision}）",
            http=409,
            exit_code=4,
            extra={"current_revision": exc.current_revision},
        ) from exc

    return 200, {
        "ok": True,
        "dry_run": False,
        "applied": True,
        "revision": new_rev,
        "engine_id": engine_id,
        "preset_id": preset["preset_id"],
        "scenario": preset["scenario"],
        "tuning_path": str(tuning_path),
        "spec": spec,
        "plan": plan,
    }


def switch_engine_preset(
    root: Path,
    mgr: Any,
    payload: dict[str, Any],
    *,
    catalog: dict[str, Any] | None = None,
    host_hw: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    """对已登记的 AtlasInfer 受管引擎执行场景化一键切换（可选立即启动/独占换血）。

    - 保留既有模型路径、持久化 /cache、GPU 设备、双端口与镜像声明；
    - 校验目标典配属于该引擎声明模型且通过零 Swap 三层资源规划；
    - 原子写 `<root>/presets/engines/<engine_id>.conf`（0600 O_NOFOLLOW）并 CAS 更新 `engines.json`；
    - `start=True` 时：若本引擎当前已由 AF 运行，执行 `mgr.restart` 使新场景生效；
      否则执行 `mgr.switch` 自动停净竞争独占 GPU 引擎并拉起目标引擎（失败自动回滚）。
    """
    if not isinstance(payload, dict):
        raise PresetError("invalid_preset_schema", "请求体必须为 JSON 对象", http=400)

    engine_id = payload.get("engine_id")
    if not isinstance(engine_id, str) or not _ENGINE_ID_RE.fullmatch(engine_id):
        raise PresetError("invalid_preset_schema", f"engine_id 非法：{engine_id!r}", http=400)

    preset_key = payload.get("preset_id")
    if not isinstance(preset_key, str) or not preset_key.strip():
        raise PresetError("invalid_preset_schema", "必须提供 preset_id", http=400)

    expected_revision = payload.get("expected_revision")
    if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
        raise PresetError("invalid_preset_schema", "expected_revision 必须为整数", http=400)

    start_now = bool(payload.get("start", True))

    view = config.read_engines(root)
    cur_rev = view["revision"]
    engines_map = copy.deepcopy(view["engines"])
    if engine_id not in engines_map:
        raise PresetError("no_such_engine", f"未找到引擎：{engine_id}", http=404, exit_code=1)

    cur_spec = engines_map[engine_id]
    if cur_spec.get("managed_adapter") != "atlasinfer":
        raise PresetError(
            "not_atlasinfer_engine",
            f"引擎 {engine_id} 不是 AtlasInfer 受管适配器（managed_adapter={cur_spec.get('managed_adapter')!r}）",
            http=422,
            exit_code=2,
        )

    preset, _, cat = resolve_preset(preset_key, catalog=catalog, root=root)
    declared_models = cur_spec.get("models") or []
    if preset["model_id"] not in declared_models:
        raise PresetError(
            "preset_model_mismatch",
            f"典配 {preset['preset_id']} 属于模型 {preset['model_id']}，与引擎 {engine_id} 声明模型 {declared_models} 不一致",
            http=422,
            exit_code=2,
        )

    plan = plan_preset(
        preset["preset_id"],
        catalog=cat,
        root=root,
        host_ram_gib=payload.get("host_ram_gib"),
        gpu_vram_gib=payload.get("gpu_vram_gib"),
        disk_kv_gib=payload.get("disk_kv_gib"),
        max_concurrency=payload.get("max_concurrency"),
        max_context=payload.get("max_context"),
        host_hw=host_hw,
    )
    if plan["blocking_errors"]:
        first = plan["blocking_errors"][0]
        raise PresetError(
            first["code"],
            first["message"],
            http=int(first.get("http", 422)),
            exit_code=2,
            extra={"blocking_errors": plan["blocking_errors"], "plan": plan},
        )

    if expected_revision != cur_rev:
        raise PresetError(
            "revision_conflict",
            f"engines.json 版本已漂移（期望 {expected_revision}，当前 {cur_rev}）",
            http=409,
            exit_code=4,
            extra={"current_revision": cur_rev},
        )

    af = preset.get("atlasfabric") or {}
    tuning_target = af.get("tuning_mount_target", "/run/atlasinfer/tuning.conf")
    cache_target = af.get("cache_mount_target", "/cache")
    tuning_path = managed_tuning_conf_path(root, engine_id)

    # 校验既有模型路径与 /cache 挂载无嵌套，并更新 tuning.conf 挂载与 params / preset_meta
    new_spec = copy.deepcopy(cur_spec)
    volumes = [
        copy.deepcopy(v) for v in (new_spec.get("volumes") or [])
        if isinstance(v, dict) and v.get("container") != tuning_target
    ]
    # 校验 cache 挂载（如在场且启用 disk_kv）不与 model 嵌套
    model_path = ((new_spec.get("assets") or {}).get("model") or {}).get("path")
    cache_vol = next((v for v in volumes if v.get("container") == cache_target), None)
    if isinstance(model_path, str) and cache_vol and isinstance(cache_vol.get("host"), str):
        if _paths_nested(Path(cache_vol["host"]), Path(model_path)) or _paths_nested(
                Path(cache_vol["host"]), Path(model_path).parent):
            raise PresetError(
                "cache_dir_nested_with_model",
                f"持久化缓存目录 {cache_vol['host']} 与模型目录嵌套",
                http=422,
                exit_code=2,
            )
        if int(plan["resources"].get("disk_kv_gib", 0)) > 0:
            _ensure_dir_0700_no_symlink(Path(cache_vol["host"]))

    volumes.append({"host": str(tuning_path), "container": tuning_target, "ro": True})
    new_spec["volumes"] = volumes
    env_map = dict(new_spec.get("env") or {})
    env_map["ATLASINFER_SECRET_CONFIG"] = tuning_target
    new_spec["env"] = env_map
    new_spec["params"] = {
        "ctx_size": int(plan["tuning"].get("max-context", 524288)),
        "batch_size": max(1, int(plan["tuning"].get("prefill-chunk") or 1024)),
    }
    old_pm = cur_spec.get("preset_meta") if isinstance(cur_spec.get("preset_meta"), dict) else {}
    avail_ids = [p["preset_id"] for p in cat["presets"] if p.get("model_id") == preset["model_id"]]
    for cp in list_custom_presets(root, model_id=preset["model_id"]):
        avail_ids.append(cp["preset_id"])
    new_spec["preset_meta"] = {
        "preset_id": preset["preset_id"],
        "active_preset_id": preset["preset_id"],
        "last_verified_preset_id": old_pm.get("last_verified_preset_id"),
        "preset_fingerprint": preset_fingerprint(plan["tuning_ini"]),
        "scenario": preset["scenario"],
        "available_presets": avail_ids,
        "catalog_schema_version": 1,
        "engine_version": plan.get("engine_version") or "0.2.27",
    }

    engines_map[engine_id] = new_spec
    _validate_next_engines(root, engines_map)

    # 若目标引擎当前已由 AF 运行且需要立即生效：必须先以旧 cur_spec 执行 stop
    # （满足 P1 managed_reclaim canonical_fingerprint(cur_spec) 强核验），再落盘新配置并 start。
    was_owned = False
    if start_now and mgr is not None:
        from . import engines as engine_mod
        try:
            kind, _ = mgr.classify(engine_id, cur_spec)
            if kind == "owned":
                was_owned = True
                mgr.stop(engine_id, cur_spec)
        except engine_mod.EngineOpError as exc:
            raise PresetError(
                exc.code,
                exc.detail,
                http=exc.http,
                exit_code=4 if exc.http == 409 else 1,
                extra={"preset_applied": False, **exc.extra},
            ) from exc

    write_tuning_conf_atomic(tuning_path, plan["tuning_ini"])
    try:
        new_rev = config.write_engines(root, engines_map, expected_revision)
    except config.RevisionConflict as exc:
        raise PresetError(
            "revision_conflict",
            f"engines.json 并发写入冲突（当前 revision {exc.current_revision}）",
            http=409,
            exit_code=4,
            extra={"current_revision": exc.current_revision},
        ) from exc

    lifecycle: dict[str, Any] | None = None
    started = False
    if start_now and mgr is not None:
        from . import engines as engine_mod
        try:
            if was_owned:
                lifecycle = mgr.start(engine_id, new_spec)
            else:
                lifecycle = mgr.switch(engine_id, engines_map)
            started = True
        except engine_mod.EngineOpError as exc:
            raise PresetError(
                exc.code,
                exc.detail,
                http=exc.http,
                exit_code=4 if exc.http == 409 else 1,
                extra={
                    "revision": new_rev,
                    "preset_applied": True,
                    "tuning_path": str(tuning_path),
                    **exc.extra,
                },
            ) from exc

    return 200, {
        "ok": True,
        "engine_id": engine_id,
        "preset_id": preset["preset_id"],
        "scenario": preset["scenario"],
        "revision": new_rev,
        "tuning_path": str(tuning_path),
        "started": started,
        "lifecycle": lifecycle,
        "spec": new_spec,
        "plan": plan,
    }


# ---------- CLI 子命令入口（atlasfabric preset <list|show|plan|validate|render|import|switch>） ----------

def _loopback_post_json(port: int, path: str, body: dict[str, Any], *, timeout: float = 240.0) -> tuple[int, dict[str, Any]]:
    """直连本机回环网关（显式禁代理、禁重定向）。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "Host": f"127.0.0.1:{port}"},
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return int(resp.status), json.loads(raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return int(exc.code), json.loads(raw)
        except ValueError:
            return int(exc.code), {"error": f"http_{exc.code}", "message": raw}
    except OSError as exc:
        return 0, {"error": "gateway_unreachable", "message": str(exc)}


def _parse_auto_num(val: str | None) -> float | None:
    if val is None or val.strip().lower() == "auto":
        return None
    try:
        return float(val)
    except ValueError as exc:
        raise PresetError("invalid_preset_schema", f"非法数值参数：{val!r}", http=400, exit_code=2) from exc


def cmd_preset(argv: list[str], root: Path) -> int:
    """`atlasfabric preset <list|show|plan|validate|render|import|switch>` CLI 分派。"""
    parser = argparse.ArgumentParser(
        prog="atlasfabric preset",
        description="AtlasInfer 分模型全长上下文 Coding Agent 内置典配规划、导入与场景一键切换",
    )
    parser.add_argument("--catalog", default=None, help="自定义典配目录 JSON 路径（离线验证用）")
    sub = parser.add_subparsers(dest="sub", required=True)

    p_list = sub.add_parser("list", help="按模型列出内置全长上下文典配清单")
    p_list.add_argument("--adapter", default=None)
    p_list.add_argument("--model", default=None)
    p_list.add_argument("--json", action="store_true", dest="as_json")

    p_show = sub.add_parser("show", help="查看单个典配或模型默认典配详情")
    p_show.add_argument("target")
    p_show.add_argument("--json", action="store_true", dest="as_json")

    p_plan = sub.add_parser("plan", help="零副作用只读三层内存与 tuning 规划")
    p_plan.add_argument("target")
    p_plan.add_argument("--ram-gib", default="auto")
    p_plan.add_argument("--vram-gib", default="auto")
    p_plan.add_argument("--ssd-gib", type=int, default=None)
    p_plan.add_argument("--concurrency", type=int, default=None)
    p_plan.add_argument("--max-context", type=int, default=None)
    p_plan.add_argument("--json", action="store_true", dest="as_json")

    p_val = sub.add_parser("validate", help="离线校验典配目录或单个 tuning.conf 文件")
    p_val.add_argument("--file", default=None, help="待校验的 tuning.conf 路径")
    p_val.add_argument("--model", default=None, help="与 --file 配套的 model_id")
    p_val.add_argument("--json", action="store_true", dest="as_json")

    p_ren = sub.add_parser("render", help="渲染 Layer-2 tuning.conf（缺省 stdout；--out 0600 原子写）")
    p_ren.add_argument("target")
    p_ren.add_argument("--out", default=None)
    p_ren.add_argument("--ram-gib", default="auto")
    p_ren.add_argument("--vram-gib", default="auto")
    p_ren.add_argument("--ssd-gib", type=int, default=None)
    p_ren.add_argument("--overwrite", action="store_true")

    p_imp = sub.add_parser("import", help="导入典配并登记受管引擎（默认 --dry-run，--apply 落盘）")
    p_imp.add_argument("target")
    p_imp.add_argument("--engine-id", required=True)
    p_imp.add_argument("--model-path", required=True)
    p_imp.add_argument("--cache-dir", required=True)
    p_imp.add_argument("--device", required=True)
    p_imp.add_argument("--port", type=int, required=True)
    p_imp.add_argument("--admin-port", type=int, required=True)
    p_imp.add_argument("--ssd-gib", type=int, default=None)
    p_imp.add_argument("--ram-gib", default="auto")
    p_imp.add_argument("--vram-gib", default="auto")
    p_imp.add_argument("--image", default=None)
    p_imp.add_argument("--model-sha256", default=None)
    p_imp.add_argument("--apply", action="store_true")
    p_imp.add_argument("--dry-run", action="store_true")
    p_imp.add_argument("--overwrite", action="store_true")
    p_imp.add_argument("--json", action="store_true", dest="as_json")

    p_sw = sub.add_parser("switch", help="对已登记 AtlasInfer 引擎一键切换场景并启动")
    p_sw.add_argument("engine_id")
    p_sw.add_argument("preset_id")
    p_sw.add_argument("--ram-gib", default="auto")
    p_sw.add_argument("--vram-gib", default="auto")
    p_sw.add_argument("--ssd-gib", type=int, default=None)
    p_sw.add_argument("--port", type=int, default=None, help="运行中网关端口（缺省自动探测）")
    p_sw.add_argument("--no-start", action="store_true", help="仅切换场景配置不触发启动/重启")
    p_sw.add_argument("--json", action="store_true", dest="as_json")

    p_save = sub.add_parser("save", help="基于既有典配派生并保存用户自定义模式预设（custom:<model_id>/<name>）")
    p_save.add_argument("target", help="<model_id>/<custom_name> 或 custom:<model_id>/<custom_name>")
    p_save.add_argument("--from", dest="from_preset", default=None, help="基础典配 ID（缺省取模型默认典配）")
    p_save.add_argument("--display-name", default=None)
    p_save.add_argument("--concurrency", type=int, default=None)
    p_save.add_argument("--max-context", type=int, default=None)
    p_save.add_argument("--ram-gib", default="auto")
    p_save.add_argument("--vram-gib", default="auto")
    p_save.add_argument("--ssd-gib", type=int, default=None)
    p_save.add_argument("--set", dest="set_pairs", action="append", default=[], help="覆盖 tuning 键值 key=val（可重复）")
    p_save.add_argument("--json", action="store_true", dest="as_json")

    p_del = sub.add_parser("delete", help="删除未被活跃引用的用户自定义模式预设")
    p_del.add_argument("target", help="custom:<model_id>/<name>")
    p_del.add_argument("--json", action="store_true", dest="as_json")

    try:
        a = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    try:
        cat = load_catalog(a.catalog)

        if a.sub == "list":
            res = list_presets(adapter=a.adapter, model_id=a.model, catalog=cat, root=root)
            if a.as_json:
                print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
            else:
                for p in res["presets"] + res.get("custom_presets", []):
                    mark = "[*]" if p.get("recommended") else ("[C]" if p.get("custom") else "   ")
                    t = p.get("tuning") or {}
                    r = p.get("resources") or {}
                    print(
                        f"{mark} {p['preset_id']}  "
                        f"ctx={t.get('max-context')} bs={t.get('max-concurrency')} "
                        f"vram~{r.get('estimated_vram_mib')}MiB "
                        f"ram_hot={r.get('recommended_host_cache_mib', t.get('host-cache-mib'))}MiB "
                        f"ssd={r.get('recommended_disk_kv_gib', t.get('disk-kv-gib'))}GiB",
                        flush=True,
                    )
            return 0

        if a.sub == "show":
            res = get_preset_detail(a.target, catalog=cat, root=root)
            print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
            return 0

        if a.sub == "plan":
            res = plan_preset(
                a.target,
                catalog=cat,
                root=root,
                host_ram_gib=_parse_auto_num(a.ram_gib),
                gpu_vram_gib=_parse_auto_num(a.vram_gib),
                disk_kv_gib=a.ssd_gib,
                max_concurrency=a.concurrency,
                max_context=a.max_context,
            )
            if a.as_json:
                print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
            else:
                r = res["resources"]
                print(
                    f"preset={res['preset_id']} scenario={res['scenario']} ok={res['ok']}\n"
                    f"VRAM~{r['estimated_vram_mib']}MiB | streamed_RAM={r['ram_streamed_kv_mib']}MiB | "
                    f"hot_RAM={r['ram_hot_kv_mib']}MiB (ceiling={r['ram_safe_ceiling_mib']}MiB) | "
                    f"SSD={r['disk_kv_gib']}GiB",
                    flush=True,
                )
                for w in res["warnings"]:
                    print(f"WARN [{w['code']}]: {w['message']}", file=sys.stderr, flush=True)
                for b in res["blocking_errors"]:
                    print(f"BLOCK [{b['code']}]: {b['message']}", file=sys.stderr, flush=True)
            return 0 if res["ok"] else 2

        if a.sub == "validate":
            if a.file:
                if not a.model or a.model not in cat["models"]:
                    raise PresetError("unknown_preset_id", f"校验单文件必须指定有效 --model：{a.model!r}", http=404, exit_code=2)
                raw_conf = Path(a.file).read_text(encoding="utf-8")
                parsed = parse_tuning_conf(raw_conf)
                issues = validate_tuning_dict(parsed, cat["models"][a.model], cat, require_long_context=True)
                out = {"ok": len(issues) == 0, "file": a.file, "model_id": a.model, "issues": issues}
            else:
                issues = validate_catalog(cat)
                out = {"ok": len(issues) == 0, "presets_count": len(cat["presets"]), "issues": issues}
            print(json.dumps(out, ensure_ascii=False, indent=2), flush=True)
            return 0 if out["ok"] else 2

        if a.sub == "render":
            plan = plan_preset(
                a.target,
                catalog=cat,
                host_ram_gib=_parse_auto_num(a.ram_gib),
                gpu_vram_gib=_parse_auto_num(a.vram_gib),
                disk_kv_gib=a.ssd_gib,
            )
            if not plan["ok"]:
                print(json.dumps({"error": plan["blocking_errors"][0]["code"],
                                  "blocking_errors": plan["blocking_errors"]}, ensure_ascii=False),
                      file=sys.stderr, flush=True)
                return 2
            if a.out:
                out_p = Path(a.out)
                if (out_p.exists() or out_p.is_symlink()) and not a.overwrite:
                    print(json.dumps({"error": "target_exists", "out": a.out}, ensure_ascii=False),
                          file=sys.stderr, flush=True)
                    return 5
                write_tuning_conf_atomic(out_p, plan["tuning_ini"])
                print(json.dumps({"ok": True, "out": str(out_p)}, ensure_ascii=False), flush=True)
            else:
                print(plan["tuning_ini"], end="", flush=True)
            return 0

        if a.sub == "import":
            dry_run = (not a.apply) or bool(a.dry_run)
            cur_rev = config.read_engines(root)["revision"]
            payload = {
                "expected_revision": cur_rev,
                "preset_id": a.target,
                "engine_id": a.engine_id,
                "model_path": a.model_path,
                "model_sha256": a.model_sha256,
                "cache_dir": a.cache_dir,
                "device": a.device,
                "port": a.port,
                "admin_port": a.admin_port,
                "image": a.image,
                "disk_kv_gib": a.ssd_gib,
                "host_ram_gib": _parse_auto_num(a.ram_gib),
                "gpu_vram_gib": _parse_auto_num(a.vram_gib),
                "overwrite": bool(a.overwrite),
                "dry_run": dry_run,
            }
            _, out = import_preset(root, payload, catalog=cat)
            print(json.dumps(out, ensure_ascii=False, indent=2), flush=True)
            return 0

        if a.sub == "save":
            tuning_overrides: dict[str, Any] = {}
            for pair in a.set_pairs or []:
                if "=" not in pair:
                    raise PresetError("invalid_preset_schema", f"--set 参数必须为 key=val：{pair!r}", http=400)
                k_raw, v_raw = pair.split("=", 1)
                k = k_raw.strip()
                vs = v_raw.strip()
                bv = _as_bool_or_none(vs)
                if bv is not None:
                    tuning_overrides[k] = bv
                else:
                    iv = _as_int_or_none(vs)
                    tuning_overrides[k] = iv if iv is not None else vs
            _, out = save_custom_preset(
                root,
                {
                    "target": a.target,
                    "base_preset_id": a.from_preset,
                    "display_name": a.display_name,
                    "max_concurrency": a.concurrency,
                    "max_context": a.max_context,
                    "disk_kv_gib": a.ssd_gib,
                    "host_ram_gib": _parse_auto_num(a.ram_gib),
                    "gpu_vram_gib": _parse_auto_num(a.vram_gib),
                    "tuning": tuning_overrides,
                },
                catalog=cat,
            )
            print(json.dumps(out, ensure_ascii=False, indent=2), flush=True)
            return 0

        if a.sub == "delete":
            _, out = delete_custom_preset(root, a.target)
            print(json.dumps(out, ensure_ascii=False, indent=2), flush=True)
            return 0

        if a.sub == "switch":
            cur_rev = config.read_engines(root)["revision"]
            payload = {
                "expected_revision": cur_rev,
                "engine_id": a.engine_id,
                "preset_id": a.preset_id,
                "start": not a.no_start,
                "host_ram_gib": _parse_auto_num(a.ram_gib),
                "gpu_vram_gib": _parse_auto_num(a.vram_gib),
                "disk_kv_gib": a.ssd_gib,
            }
            if not a.no_start:
                gw_port = a.port or connect.read_running_port(root)
                if gw_port is None:
                    raise PresetError(
                        "gateway_not_running",
                        "未检测到运行中的本机网关，无法执行在线启动/切换（如需仅更新配置请加 --no-start）",
                        http=503,
                        exit_code=1,
                    )
                code, out = _loopback_post_json(gw_port, "/admin/engines/presets/switch", payload)
                print(json.dumps(out, ensure_ascii=False, indent=2), flush=True)
                if code == 200:
                    return 0
                return 4 if code == 409 else (2 if code in (400, 404, 422) else 1)
            _, out = switch_engine_preset(root, None, payload, catalog=cat)
            print(json.dumps(out, ensure_ascii=False, indent=2), flush=True)
            return 0

    except PresetError as exc:
        if getattr(a, "as_json", False):
            print(json.dumps(exc.to_payload(), ensure_ascii=False, indent=2), flush=True)
        else:
            print(json.dumps(exc.to_payload(), ensure_ascii=False), file=sys.stderr, flush=True)
        return exc.exit_code
    except OSError as exc:
        print(json.dumps({"error": "io_error", "message": str(exc)}, ensure_ascii=False),
              file=sys.stderr, flush=True)
        return 1
    return 0
