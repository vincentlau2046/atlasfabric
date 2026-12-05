"""0.1.6 显式导入首批：IF 配置根 → AF（快照预览 → 确认 → CAS 写入）。

语义（delivery 文档 §5）：
- 只读一致快照；预览不含密钥值；确认后才写 AF 根（仅 config 域，绝不写源）。
- 源指纹 = 关键文件集 sha256；同指纹重复 apply → noop（无副本）。
- 鉴权域例外：IF security.db 仅存 digest（不可逆哈希），明文密钥不可迁移——
  如实返回 migratable=false，绝不伪造凭据。
- 冲突（同名不同值）必须显式 overwrite；引擎模型冲突 fail-closed 永不旁路。
- 失败不半写：CAS 驱动，冲突重试，未成功不落 state。

源解析：cloud_provider.yaml 为 IF yaml.safe_dump 块风格——本模块带一个
**最小 YAML 子集解析器**（网关 stdlib-only 红线，不引第三方）。支持块映射、
标量块序列、plain/引号标量、注释、空行；锚点 / flow / 多行标量 / Tab 缩进
一律拒绝（fail-closed → unparseable）。
"""

import hashlib
import json
import sqlite3
from pathlib import Path

from . import config

_IMPORT_FILES = ("cloud_provider.yaml", "security.db")
_KEYS_NOTE = ("IF security.db 仅存 digest（不可逆哈希），明文密钥不可迁移；"
              "请在 AF 重新生成并发放")


class ImportSourceError(Exception):
    """源路径/内容不可用（→ 端点 400 invalid_import_source）。"""


class ImportConfirmationRequired(Exception):
    """缺 confirmed=true（→ 端点 400 confirmation_required）。"""


class ImportConflict(Exception):
    """存在冲突（→ 端点 409 import_conflict）。"""

    def __init__(self, message, conflicts):
        super().__init__(message)
        self.conflicts = conflicts


class _YamlError(Exception):
    pass


# ── 最小 YAML 子集解析器 ────────────────────────────────────────────────


def _strip_comment(line):
    in_quote = None
    for i, ch in enumerate(line):
        if in_quote:
            if ch == in_quote:
                in_quote = None
        elif ch in "\"'":
            in_quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


def _unquote(s):
    q = s[0]
    body = s[1:-1] if s.endswith(q) and len(s) >= 2 else s[1:]
    if q == "'":
        return body.replace("''", "'")
    return body.replace('\\"', '"').replace("\\\\", "\\")


def _parse_scalar(s):
    if not s:
        return ""
    if s[0] in "{[":
        # IF yaml.safe_dump 把空列表/空映射写成 flow 风格 —— 仅空的 [] / {} 放行，
        # 非空 flow 一律拒绝（fail-closed）
        if s == "[]":
            return []
        if s == "{}":
            return {}
        raise _YamlError("flow style not supported（IF 导出为块风格）")
    if s[0] in "\"'":
        if len(s) < 2 or not s.endswith(s[0]):
            raise _YamlError("unterminated quoted scalar")
        return _unquote(s)
    if s in ("~", "null", "Null", "NULL"):
        return None
    if s in ("true", "True", "TRUE"):
        return True
    if s in ("false", "False", "FALSE"):
        return False
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        pass
    return s


def _split_key(s):
    if s[0] in "\"'":
        end = s.find(s[0], 1)
        if end == -1:
            raise _YamlError("unterminated quoted key")
        key = _unquote(s[:end + 1])
        rest = s[end + 1:]
        if not rest.startswith(":"):
            raise _YamlError("expected ':' after quoted key")
        return key, rest[1:].strip()
    pos = s.find(":")
    if pos == -1:
        raise _YamlError("mapping line without ':'")
    key = s[:pos].strip()
    rest = s[pos + 1:]
    if rest and not rest[0] in " \t":
        raise _YamlError("plain key with inline colon")
    return key, rest.strip()


def _indent_of(line):
    return len(line) - len(line.lstrip(" "))


def _parse_seq(lines, idx, indent):
    out = []
    while idx < len(lines):
        line = lines[idx]
        if _indent_of(line) != indent or not line.lstrip().startswith("-"):
            break
        rest = line.strip()[1:].strip()
        if not rest:
            idx += 1
            if idx < len(lines) and _indent_of(lines[idx]) > indent:
                item, idx = _parse_block(lines, idx, _indent_of(lines[idx]))
                out.append(item)
            else:
                out.append(None)
            continue
        if rest[0] in "\"'":
            out.append(_parse_scalar(rest))
            idx += 1
            continue
        if ": " in rest or rest.endswith(":"):
            raise _YamlError("sequence of mappings not supported（IF 导出为标量序列）")
        out.append(_parse_scalar(rest))
        idx += 1
    return out, idx


def _parse_map(lines, idx, indent):
    out = {}
    while idx < len(lines):
        line = lines[idx]
        cur = _indent_of(line)
        if cur < indent:
            break
        if cur > indent:
            raise _YamlError("unexpected indent")
        s = line.strip()
        if s.startswith("- "):
            break
        key, rest = _split_key(s)
        if rest:
            out[key] = _parse_scalar(rest)
            idx += 1
            continue
        idx += 1
        if idx < len(lines) and _indent_of(lines[idx]) > indent:
            out[key], idx = _parse_block(lines, idx, _indent_of(lines[idx]))
        elif idx < len(lines) and _indent_of(lines[idx]) == indent \
                and lines[idx].lstrip().startswith("- "):
            out[key], idx = _parse_seq(lines, idx, indent)  # 同缩进序列
        else:
            out[key] = None
    return out, idx


def _parse_block(lines, idx, indent):
    if lines[idx].lstrip().startswith("- "):
        return _parse_seq(lines, idx, indent)
    return _parse_map(lines, idx, indent)


def _parse_yaml_subset(text):
    lines = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = _strip_comment(raw).rstrip()
        if not line.strip():
            continue
        lead = line[:len(line) - len(line.lstrip())]
        if "\t" in lead:
            raise _YamlError("tab indentation not supported")
        lines.append(line)
    if not lines:
        return None
    value, idx = _parse_block(lines, 0, _indent_of(lines[0]))
    if idx != len(lines):
        raise _YamlError("unconsumed content at line %d" % (idx + 1))
    return value


# ── 源读取与规整 ────────────────────────────────────────────────────────


def _af_base_url(openai_base):
    """IF openai_base 含 /v1（转发自拼），AF base_url 不带 /v1（网关自拼）——剥离。"""
    b = (openai_base or "").strip().rstrip("/")
    if b.endswith("/v1"):
        b = b[:-3]
    return b


def _provider_records(doc):
    if doc is None:
        return []
    if not isinstance(doc, dict) or not isinstance(doc.get("providers"), dict):
        raise _YamlError("providers mapping missing")
    out = []
    for name, rec in doc["providers"].items():
        if not isinstance(rec, dict):
            continue
        enabled = rec.get("enabled_models")
        if isinstance(enabled, list) and enabled:
            models = [m for m in enabled if isinstance(m, str) and m]
        else:
            mdict = rec.get("models")
            models = sorted(mdict.keys()) if isinstance(mdict, dict) else []
        base = rec.get("openai_base")
        out.append({"name": str(name),
                    "openai_base": base if isinstance(base, str) else "",
                    "api_key": rec.get("api_key")
                    if isinstance(rec.get("api_key"), str) else "",
                    "models": models})
    return out


def _scan_keys(source):
    db = source / "security.db"
    if not db.exists():
        return {"count": 0, "migratable": False,
                "note": "源根无 security.db（无 API Key 元数据）"}
    con = sqlite3.connect("file:%s?mode=ro" % db.as_posix(), uri=True)
    try:
        row = con.execute("SELECT COUNT(*) FROM api_keys").fetchone()
        count = int(row[0]) if row else 0
    finally:
        con.close()
    return {"count": count, "migratable": False, "note": _KEYS_NOTE}


def _fingerprint(source):
    h = hashlib.sha256()
    for name in _IMPORT_FILES:
        p = source / name
        h.update(name.encode())
        if p.exists():
            h.update(hashlib.sha256(p.read_bytes()).digest())
        else:
            h.update(b"\x00missing")
    return h.hexdigest()


def _load(source):
    """读取源 → (候选记录（含 api_key，内部用）, keys 信息, unparseable, 指纹)。"""
    source = Path(source)
    if not source.is_dir():
        raise ImportSourceError("source_path 不是目录: %s" % source)
    unparseable = []
    records = []
    ypath = source / "cloud_provider.yaml"
    if ypath.exists():
        try:
            doc = _parse_yaml_subset(ypath.read_text(encoding="utf-8"))
            records = _provider_records(doc)
        except (_YamlError, UnicodeDecodeError) as exc:
            unparseable.append({"file": "cloud_provider.yaml", "error": str(exc)})
    else:
        unparseable.append({"file": "cloud_provider.yaml", "error": "文件不存在"})
    try:
        keys = _scan_keys(source)
    except (sqlite3.Error, ValueError) as exc:
        unparseable.append({"file": "security.db", "error": str(exc)})
        keys = {"count": 0, "migratable": False, "note": "security.db 不可读"}
    return records, keys, unparseable, _fingerprint(source)


def _engine_model_owner(engines, model):
    for eid, spec in engines.items():
        if isinstance(spec, dict) and model in (spec.get("models") or []):
            return eid
    return None


def _analyze(root, records):
    """候选 × AF 现状 → (预览行（无密钥值）, conflicts)。"""
    af = config.read_upstreams(root)["upstreams"]
    engines = config.read_engines(root)["engines"]
    rows = []
    conflicts = []
    for rec in records:
        base = _af_base_url(rec["openai_base"])
        rows.append({"name": rec["name"], "base_url": base,
                     "models": rec["models"], "has_key": bool(rec["api_key"])})
        existing = af.get(rec["name"])
        if isinstance(existing, dict) and (
                existing.get("base_url") != base
                or list(existing.get("models") or []) != rec["models"]):
            conflicts.append({"name": rec["name"], "kind": "upstream",
                              "reason": "同名 upstream 内容不同（base_url/models）"})
            continue
        for m in rec["models"]:
            owner = _engine_model_owner(engines, m)
            if owner is not None:
                conflicts.append({"name": rec["name"], "kind": "engine",
                                  "reason": "模型 %s 与引擎(engine) %s 声明冲突"
                                            "（路由 fail-closed，overwrite 不可旁路）"
                                            % (m, owner)})
                break
    return rows, conflicts


def preview(root, source):
    """只读预览：候选 upstream（不含密钥值）+ keys 元数据 + 冲突 + 不可解析清单。"""
    records, keys, unparseable, fp = _load(source)
    rows, conflicts = _analyze(root, records)
    return {"source_fingerprint": fp, "upstreams": rows, "keys": keys,
            "conflicts": conflicts, "unparseable": unparseable}


def apply(root, source, confirmed=False, overwrite=False):
    """确认后 CAS 写入 AF 根（仅 upstreams 域；keys 域绝不写入）。"""
    if not confirmed:
        raise ImportConfirmationRequired("缺少 confirmed=true 显式确认")
    records, keys, unparseable, fp = _load(source)
    if unparseable:
        raise ImportSourceError("源不可解析: "
                                + json.dumps(unparseable, ensure_ascii=False))
    _, conflicts = _analyze(root, records)
    engine_conflicts = [c for c in conflicts if c["kind"] == "engine"]
    if engine_conflicts:
        raise ImportConflict("引擎模型冲突（fail-closed，不可 overwrite）",
                             engine_conflicts)
    upstream_conflicts = [c for c in conflicts if c["kind"] == "upstream"]
    if upstream_conflicts and not overwrite:
        raise ImportConflict("存在同名冲突且未指定 overwrite", upstream_conflicts)

    state_path = Path(root) / "data" / "import_state.json"
    if state_path.exists():
        try:
            prev = json.loads(state_path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            prev = {}
        if prev.get("source_fingerprint") == fp and prev.get("status") == "applied":
            return {"status": "noop", "imported_upstreams": [], "skipped": [],
                    "fingerprint": fp, "applied_at": prev.get("applied_at"),
                    "keys": keys}

    imported, skipped = [], []
    for _ in range(3):
        view = config.read_upstreams(root)
        cur = dict(view["upstreams"])
        for rec in records:
            name = rec["name"]
            candidate = {"base_url": _af_base_url(rec["openai_base"]),
                         "api_key": rec["api_key"], "models": rec["models"]}
            existing = cur.get(name)
            if isinstance(existing, dict) and (
                    existing.get("base_url") == candidate["base_url"]
                    and list(existing.get("models") or []) == candidate["models"]
                    and existing.get("api_key") == candidate["api_key"]):
                skipped.append(name)  # 同内容幂等，不重写
                continue
            imported.append(name)
            cur[name] = candidate
        try:
            config.write_upstreams(root, cur, view["revision"])
            break
        except config.RevisionConflict:
            continue
    else:
        raise ImportSourceError("upstreams CAS 争用（重试 3 次未成功）")

    applied_at = config.now_iso()
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(
        {"source_fingerprint": fp, "status": "applied", "applied_at": applied_at,
         "imported_upstreams": imported, "skipped": skipped,
         "keys_note": keys.get("note", "")}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    return {"status": "applied", "imported_upstreams": imported,
            "skipped": skipped, "fingerprint": fp, "applied_at": applied_at,
            "keys": keys}
