"""0.1.6 显式导入首批：IF 配置根 → AF（快照预览 → 确认 → CAS 写入）。

语义（delivery 文档 §5 + 0.1.6 终审修复）：
- 只读一致快照：解析与指纹来自**同一次字节读取**（单读快照，解析中转/重放
  不产生「A 数据挂 B 指纹」）；预览不含密钥值；确认后才写 AF 根（仅 config
  域，绝不写源）。
- 源指纹 = 关键文件集 sha256（cloud_provider.yaml / security.db / security.db-wal
  / secrets.env，缺文件按 missing 参与）；同指纹且目标内容复核一致 → noop；
  目标缺项则真导入（noop 永不以指纹单独放行）。
- 密钥引用：IF 导出器把明文转 `${ENV_VAR}` 引用 + secrets.env 明文（v4.7.0）。
  引用**只**从显式提供的快照内 secrets.env 解析，绝不回落网关进程环境；
  不可解析 → invalid 清单 + apply 拒写（fail-closed）。
- 鉴权域例外：IF security.db 仅存 digest（不可逆哈希），明文密钥不可迁移——
  如实返回 migratable=false，绝不伪造凭据。
- IF enabled: false 的 provider 如实跳过（不在 AF 激活）；无 base / 无模型 /
  不可解析引用的 provider 进 invalid 清单，apply 拒写（导入不绕过校验语义）。
- 冲突（同名不同值，含密钥差异——内部比较不显示）必须显式 overwrite；
  overwrite 保留 AF 侧专有字段（anthropic_native 等源外字段）；
  引擎模型冲突 fail-closed 永不旁路，且**独立于**同名冲突被检查。
- 冲突判定绑定被提交的 revision：每次 CAS 尝试内对当次读到的视图重分析
  （upstreams 与 engines 两域同查），累加器逐次重置。
- 失败不半写：CAS 驱动；状态账本原子替换；apply 可选绑定 expected_fingerprint
  （确认必须对应预览时的源现状）。

源解析：cloud_provider.yaml 为 IF yaml.safe_dump 块风格——本模块带一个
**最小 YAML 子集解析器**（网关 stdlib-only 红线，不引第三方）。支持块映射、
标量块序列、plain/引号标量、注释、空行、空 flow（[] / {}）；锚点 / 别名 /
flow 集合 / 多行指示符 / Tab 缩进 / 重复键一律拒绝（fail-closed → unparseable）。
"""

import hashlib
import ipaddress
import json
import os
import re
import shutil
import socket
import sqlite3
import stat
import tempfile
import time
import urllib.parse
from pathlib import Path

from . import config
from . import packs as packs_mod

# 快照成员（单次读取；指纹与解析共用同一份字节）
_IMPORT_FILES = ("cloud_provider.yaml", "security.db", "security.db-wal", "secrets.env")
_KEYS_NOTE = ("IF security.db 仅存 digest（不可逆哈希），明文密钥不可迁移；"
              "请在 AF 重新生成并发放")
_REF_RE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")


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
    if s[0] in "&*|>":
        # 锚点 / 别名 / 多行指示符：本解析器不支持，绝不静默变字面量
        raise _YamlError("unsupported YAML indicator %r（锚点/别名/多行不支持）" % s[0])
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
        if key in out:
            raise _YamlError("duplicate mapping key（fail-closed）")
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


# ── secrets.env（IF 导出器 v4.7.0 起的明文宿主）─────────────────────────


def _parse_secrets_env(blob):
    """KEY=VALUE 行式解析（容忍 CRLF/注释/成对引号）；仅用于源内引用解析。"""
    out = {}
    for raw in (blob or b"").decode("utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        if k:
            out[k] = v
    return out


# ── 单读快照 ────────────────────────────────────────────────────────────


def _snapshot(source):
    """单次读取源成员 → (blobs, unparseable)。symlink 成员拒收（fail-closed）。"""
    blobs = {}
    unparseable = []
    for name in _IMPORT_FILES:
        p = source / name
        try:
            if p.is_symlink():
                unparseable.append({"file": name, "error": "symlink 成员不纳入快照"})
                continue
            if p.is_file():
                blobs[name] = p.read_bytes()
        except OSError as exc:
            unparseable.append({"file": name, "error": str(exc)})
    return blobs, unparseable


def _fingerprint(blobs):
    h = hashlib.sha256()
    for name in _IMPORT_FILES:
        h.update(name.encode())
        h.update(hashlib.sha256(blobs.get(name, b"\x00missing")).digest())
    return h.hexdigest()


def _scan_keys(main_blob, wal_blob=None):
    """security.db 单读快照 → api_keys 计数。

    main+wal 字节并置落 0700 私有临时目录后按 SQLite 原生打开——WAL 模式
    源（含已提交未 checkpoint 的 -wal 帧）的恢复语义与真实读取一致；
    不用 URI 拼源路径（特殊字符目录名天然安全）。
    """
    if main_blob is None:
        return {"count": 0, "migratable": False,
                "note": "源根无 security.db（无 API Key 元数据）"}
    tmpdir = Path(tempfile.mkdtemp(prefix="af-import-keys-"))
    try:
        os.chmod(tmpdir, 0o700)
        dbp = tmpdir / "security.db"
        dbp.write_bytes(main_blob)
        if wal_blob is not None:
            (tmpdir / "security.db-wal").write_bytes(wal_blob)
        con = sqlite3.connect(str(dbp))
        try:
            row = con.execute("SELECT COUNT(*) FROM api_keys").fetchone()
            count = int(row[0]) if row else 0
        finally:
            con.close()
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return {"count": count, "migratable": False, "note": _KEYS_NOTE}


# ── 源规整（引用解析 + enabled/invalid 语义）────────────────────────────


def _af_base_url(openai_base):
    """IF 端点 → AF base_url：剥 /v1（网关自拼版本段）、剥 userinfo、丢 query/fragment。

    安全评审 #3/#4：鉴权值唯一归 secrets/<ref>——URL 一律重建为
    scheme://host[:port]/path 形态（userinfo/query/fragment 不落 bindings.json，
    预览也零外泄）；端口越界等取值错误不炸（原样返回，由校验层拒收）。"""
    b = (openai_base or "").strip()
    try:
        parts = urllib.parse.urlsplit(b)
    except ValueError:
        return b.rstrip("/")
    host = parts.hostname or ""
    if ":" in host and not host.startswith("["):
        host = "[%s]" % host
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = host + (":%d" % port if port else "")
    path = (parts.path or "").rstrip("/")
    if path.endswith("/v1"):
        path = path[:-3]
    return urllib.parse.urlunsplit((parts.scheme, netloc, path, "", ""))


def _http_url_problem(u):
    """http(s) 端点校验：返回问题描述或 None（可收）。

    安全评审 #4/#5：scheme/主机名/端口一并验——端口越界在 .port 取值时才抛
    ValueError，只 urlsplit 试解析拦不住（原实现会以 500 炸预览/apply）；
    空白/控制字符在解析前拒收（urlsplit 会静默剥 tab/换行——原始串带垃圾
    该 invalid 让操作者改源，而非清洗后入库）。"""
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in u):
        return "含空白或控制字符"
    try:
        parts = urllib.parse.urlsplit(u)
    except ValueError:
        return "无法解析"
    if not parts.hostname:
        return "缺主机名"
    try:
        parts.port
    except ValueError:
        return "端口越界"
    return None


def _is_loopback_url(url):
    """回环端点判定（0.1.9 B 导入分类判据）：host 解析为回环地址。

    实测 IF ~/.inferfabric/cloud_provider.yaml：本机引擎适配端以回环 provider
    形态在册（如 openai_base: http://127.0.0.1:10100/v1）——此类上游导入后
    默认禁用（端点是源机回环，目标机直接启用即黑洞路由）。

    安全评审 #1：不能只认 "127." 前缀/localhost/::1 字面——数值缩写
    （十进制 2130706433、hex 0x7f.*、缺省 octet 127.1）与 IPv4-mapped
    （::ffff:127.0.0.1）都解析到回环，伪装成云会被默认启用（串机黑洞）。"""
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        mapped = getattr(ip, "ipv4_mapped", None)
        if mapped is not None:
            return mapped.is_loopback  # ::ffff:127.0.0.1 → IPv4 回环
        return ip.is_loopback
    try:
        raw = socket.inet_aton(host)  # 数值缩写（十进制/hex/octal 组合，不做 DNS）
    except OSError:
        return False
    return raw[0] == 127


def _redact_base(url):
    """预览展示用：剥 userinfo（凭据不进预览）；解析失败不回显原文（评审 #3）。"""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return ""
    if parts.username is None and parts.password is None:
        return url
    host = parts.hostname or ""
    if ":" in host and not host.startswith("["):
        host = "[%s]" % host
    netloc = host + (":%d" % parts.port if parts.port else "")
    return urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def _provider_records(doc, secrets_map):
    """providers 段 → (records, disabled, invalid)。引用只从快照内 secrets.env 解析。"""
    if doc is None:
        return [], [], []
    if not isinstance(doc, dict) or not isinstance(doc.get("providers"), dict):
        raise _YamlError("providers mapping missing")
    records, skipped, invalid = [], [], []
    for name, rec in doc["providers"].items():
        name = str(name)
        if not isinstance(rec, dict):
            invalid.append({"name": name, "reason": "provider 段不是映射"})
            continue
        if rec.get("enabled") is False:
            skipped.append({"name": name,
                            "reason": "IF 侧 enabled: false（不在 AF 激活）"})
            continue
        raw_key = rec.get("api_key")
        raw_key = raw_key if isinstance(raw_key, str) else ""
        ref = _REF_RE.match(raw_key.strip())
        if ref:
            resolved = secrets_map.get(ref.group(1))
            if not resolved:
                # fail-closed：行保留（has_key=False）、进 invalid 清单，apply 拒写
                invalid.append({"name": name,
                                "reason": "密钥引用 ${%s} 在源 secrets.env 中无法解析"
                                          % ref.group(1)})
                api_key = ""
            else:
                api_key = resolved
        else:
            api_key = raw_key
        base = rec.get("openai_base")
        base = base.strip() if isinstance(base, str) else ""
        if not base.startswith(("http://", "https://")):
            invalid.append({"name": name,
                            "reason": "openai_base 缺失或非 http(s) URL"})
            continue
        anth = rec.get("anthropic_base")
        anth = anth.strip() if isinstance(anth, str) else ""
        if anth and not anth.startswith(("http://", "https://")):
            invalid.append({"name": name,
                            "reason": "anthropic_base 非 http(s) URL"})
            continue
        # 安全评审 #4：scheme 之外再验主机名/端口/可解析性——问题进 invalid
        # 清单 fail-closed，绝不以 500 炸预览/apply
        malformed = False
        for label, u in (("openai_base", base), ("anthropic_base", anth)):
            if not u:
                continue
            problem = _http_url_problem(u)
            if problem is None:
                continue
            invalid.append({"name": name, "reason": f"{label} {problem}"})
            malformed = True
        if malformed:
            continue
        enabled = rec.get("enabled_models")
        if isinstance(enabled, list) and enabled:
            models = [m for m in enabled if isinstance(m, str) and m]
        else:
            mdict = rec.get("models")
            models = sorted(mdict.keys()) if isinstance(mdict, dict) else []
        if not models:
            invalid.append({"name": name, "reason": "无可导入模型（enabled_models 与 models 均空）"})
            continue
        records.append({"name": name, "openai_base": base,
                        "anthropic_base": anth,
                        # B 导入分类：回环端点 = IF 本机引擎适配（默认禁用），其余 = 云
                        # （终审 I15：anthropic 端点同判——公网 openai_base 配回环
                        # anthropic_base 也是源机引擎适配，按云启用即黑洞路由）
                        "category": ("engine" if _is_loopback_url(base)
                                     or _is_loopback_url(anth) else "cloud"),
                        "api_key": api_key, "models": models})
    return records, skipped, invalid


def _load(source):
    """单读快照 → (records, skipped, invalid, keys, unparseable, fingerprint)。"""
    source = Path(source)
    if not source.is_dir():
        raise ImportSourceError("source_path 不是目录: %s" % source)
    blobs, unparseable = _snapshot(source)
    records, skipped, invalid = [], [], []
    if "cloud_provider.yaml" not in blobs:
        unparseable.append({"file": "cloud_provider.yaml", "error": "文件不存在"})
    else:
        try:
            doc = _parse_yaml_subset(
                blobs["cloud_provider.yaml"].decode("utf-8"))
            records, skipped, invalid = _provider_records(
                doc, _parse_secrets_env(blobs.get("secrets.env")))
        except (_YamlError, UnicodeDecodeError) as exc:
            unparseable.append({"file": "cloud_provider.yaml", "error": str(exc)})
    try:
        keys = _scan_keys(blobs.get("security.db"), blobs.get("security.db-wal"))
    except (sqlite3.Error, ValueError, OSError) as exc:
        unparseable.append({"file": "security.db", "error": str(exc)})
        keys = {"count": 0, "migratable": False, "note": "security.db 不可读"}
    return records, skipped, invalid, keys, unparseable, _fingerprint(blobs)


# ── 分析与写入 ──────────────────────────────────────────────────────────


def _engine_model_owner(engines, model):
    for eid, spec in engines.items():
        if isinstance(spec, dict) and model in (spec.get("models") or []):
            return eid
    return None


def _record_equal(existing, base, api_key, models, anth_base=None):
    """内容等价（幂等 skip / noop 复核 / 冲突判定的共同依据）。

    安全评审 #4：源**声明** anthropic 端点时，落点一致性计入内容——变了就是
    冲突（需 overwrite），不得 noop/skip 静默沿用旧落点；源未声明（None/""）
    不比较（不推翻管理员后加的双端点，幂等语义保持 0.1.8）。"""
    if not (isinstance(existing, dict)
            and existing.get("base_url") == base
            and (existing.get("api_key") or "") == api_key
            and list(existing.get("models") or []) == models):
        return False
    if anth_base:
        # 评审 #4：stored 值原样比对（不得二次剥 /v1 判等——/v1 形 binding 与
        # AF 形源声明的逐字直通落点不同，判等会吞掉归一机会；userinfo 残留
        # 同理判不等，经冲突 overwrite 消毒）
        cur = (existing.get("_bnd") or {}).get("anthropic_base_url") or ""
        if cur != anth_base:
            return False
    return True


def _af_merged_view(root):
    """当前 profiles ⨝ bindings ⨝ secrets → 旧形对照视图（A1 分层适配层）。

    entry = {base_url, api_key, models, anthropic_native, _prof, _bnd}；
    _prof/_bnd 为原始 profile/binding（写回时原样保留，导入不改既有接入声明）。
    含 disabled/unbound 条目——导入冲突按名字全量判定，unbound 也占名。"""
    profs = config.read_profiles(root)["profiles"]
    bnds = config.read_bindings(root)["bindings"]
    out = {}
    for pid, prof in profs.items():
        bnd = bnds.get(pid)
        if not isinstance(bnd, dict):
            bnd = {}
        ref = prof.get("credential_ref")
        out[pid] = {
            "base_url": bnd.get("openai_base_url") or "",
            "api_key": (config.read_secret(root, ref) or "") if isinstance(ref, str) else "",
            "models": list(prof.get("models") or []),
            "anthropic_native": bool(bnd.get("anthropic_base_url")),
            "_prof": prof,
            "_bnd": bnd,
        }
    return out


def _profile_route_winners(entries) -> dict:
    """S5b #7：profile 域裸名路由胜者预演（server._resolve_direct_target
    tier2/tier3 同序——default_route 启用源 > 字典序首启用源；仅统计
    enabled ∧ openai 端点绑定）。entries = _af_merged_view 形（含 _prof/_bnd
    既有条目）混 _candidate_for 形（overwrite 候选，管理员态在 _keep）；
    返回 {model: pid}（仅仍有启用 profile 源命中的模型）。导入前后各算一次，
    胜者变化 = 导入将静默改派既有裸名路由。"""
    eff: dict[str, dict] = {}
    for pid, e in (entries or {}).items():
        if not isinstance(e, dict):
            continue
        prof = e.get("_prof")
        keep = e.get("_keep") if isinstance(e.get("_keep"), dict) else {}
        if isinstance(prof, dict):
            enabled = prof.get("enabled") is True
            default_route = prof.get("default_route", False) is True
            bnd = e.get("_bnd")
            bound = (isinstance(bnd, dict)
                     and bool(bnd.get("openai_base_url")))
        else:
            enabled = (keep.get("enabled") if isinstance(keep.get("enabled"),
                                                         bool)
                       else e.get("category", "cloud") != "engine")
            default_route = keep.get("default_route") is True
            bound = bool(e.get("base_url"))
        if not (enabled and bound):
            continue
        eff[pid] = {"models": [m for m in (e.get("models") or [])
                               if isinstance(m, str)],
                    "default_route": default_route}
    winners: dict[str, str] = {}
    for pid, rec in eff.items():
        for m in rec["models"]:
            cur = winners.get(m)
            if cur is None or (not eff[pid]["default_route"],
                               pid) < (not eff[cur]["default_route"], cur):
                winners[m] = pid
    return winners


def _analyze_views(af, engines, records):
    """候选 × 指定视图 → (预览行（无密钥值）, conflicts)。

    引擎模型冲突**独立于**同名冲突检查（终审 C3：不得因 upstream 冲突短路）。
    """
    rows = []
    conflicts = []
    for rec in records:
        base = _af_base_url(rec["openai_base"])
        anth = rec.get("anthropic_base") or ""
        # 冲突按派生 pid 对账（安全评审）：写落点是 derive_profile_id(name)，
        # 预览/apply 若按原名查 pid 键控视图，不安全源名会漏判直接覆盖。
        existing = af.get(config.derive_profile_id(rec["name"]))
        # 自动评审 #9：enabled 报告落盘后状态——既有档案（overwrite/no-op 均
        # 保留管理员态，I8）以其 enabled 为准；新条目才按分类给默认。
        keep_enabled = (existing["_prof"].get("enabled")
                        if isinstance(existing, dict)
                        and isinstance(existing.get("_prof"), dict) else None)
        rows.append({"name": rec["name"], "base_url": _redact_base(base),
                     "models": rec["models"], "has_key": bool(rec["api_key"]),
                     # B 导入分类：逐条展示分类/默认开关/anthropic 接入声明
                     # （ingress.anthropic 是声明非派生，恒 true，与 0.1.7 一致）
                     "category": rec.get("category", "cloud"),
                     "enabled": keep_enabled if isinstance(keep_enabled, bool)
                                else rec.get("category", "cloud") != "engine",
                     "ingress_anthropic": True,
                     "anthropic_mode": "passthrough" if anth else "bridge",
                     "anthropic_base_url": _redact_base(anth) or None})
        if existing is not None and not _record_equal(existing, base, rec["api_key"],
                                                      rec["models"],
                                                      _af_base_url(anth)):
            # 同名才是冲突；AF 尚不存在的新上游不是冲突
            conflicts.append({"name": rec["name"], "kind": "upstream",
                              "reason": "同名 upstream 内容不同"
                                        "（base_url/models/密钥/anthropic 端点）"})
        for m in rec["models"]:
            owner = _engine_model_owner(engines, m)
            if owner is not None:
                conflicts.append({"name": rec["name"], "kind": "engine",
                                  "reason": "模型 %s 与引擎(engine) %s 声明冲突"
                                            "（路由 fail-closed，overwrite 不可旁路）"
                                            % (m, owner)})
                break
    # S5b #7：裸名路由胜者守卫——导入前后有效目的地对比（profile 域 tier2/
    # tier3 同序），胜者被静默改派 → preview 点名 + apply fail-closed。
    # 只点名「profile → 另一 profile」的胜者翻转（D4 跨源同名合法化后的静默
    # 接管形态）；胜者消失（模型被 overwrite 撤下）属内容变化，预览行已列。
    before_winners = _profile_route_winners(af)
    after = dict(af)
    for rec in records:
        pid = config.derive_profile_id(rec["name"])
        existing = af.get(pid)
        base = _af_base_url(rec["openai_base"])
        if _record_equal(existing, base, rec["api_key"], rec["models"],
                         _af_base_url(rec.get("anthropic_base") or "")):
            continue   # 同内容幂等（apply skipped 同判）：不改写不参差
        after[pid] = _candidate_for(rec, existing)
    after_winners = _profile_route_winners(after)
    for model in sorted(set(before_winners) & set(after_winners)):
        incumbent = before_winners[model]
        challenger = after_winners[model]
        if incumbent != challenger:
            conflicts.append({
                "name": model, "kind": "route",
                "reason": "裸名路由胜者将改变：模型 %s 有效目的地 %s → %s"
                          "（导入不得静默改派既有裸名路由；显式改派走 profiles"
                          " default_route，或 overwrite=true 显式接受本次变化）"
                          % (model, incumbent, challenger)})
    return rows, conflicts


def _candidate_for(rec, existing):
    """写入候选（旧形）：源三字段 + 既有 anthropic_native 直通声明。

    A1 分层后 schema fail-closed 拒收未知字段，源外自由字段不再保留。"""
    base = _af_base_url(rec["openai_base"])
    cand = {"base_url": base, "api_key": rec["api_key"],
            "models": list(rec["models"]),
            "category": rec.get("category", "cloud")}
    anth = rec.get("anthropic_base") or ""
    if anth:
        # 源显式 anthropic 端点 → 剥离 /v1 落 binding（AF 约定：base 不带 /v1）
        cand["anthropic_base"] = _af_base_url(anth)
    elif isinstance(existing, dict) and existing.get("anthropic_native"):
        cand["anthropic_native"] = True
    if isinstance(existing, dict) and isinstance(existing.get("_prof"), dict):
        # 终审 I8：内容变化的 overwrite 不得改管理员态——enabled/ingress/source/
        # note/default_route 从既有档案随身携带（_keep），落盘时原样回填（源只定
        # source 三字段）。S5b #4：default_route 同属管理员态——凭据重导入不得
        # 丢（否则两 profile 同模型时裸名路由胜者被导入静默翻转）。
        ep = existing["_prof"]
        cand["_keep"] = {"enabled": ep.get("enabled"), "source": ep.get("source"),
                         "note": ep.get("note", ""),
                         "ingress": dict(ep.get("ingress") or {}),
                         "default_route": ep.get("default_route")}
    return cand


def _write_af_upstreams(root, cur, profs_expected, bnds_expected, source_host=None):
    """旧形候选 map → profiles+bindings+secrets 双 CAS 写（先 profiles 后 bindings）。

    既有条目（带 _prof/_bnd）原样回写（不改 source/ingress/kind，双端点 URL 保真）；
    内容变化的 overwrite 候选经 _keep 回填管理员态（enabled/ingress/source/note/
    default_route，终审 I8 + S5b #4——源内容只定 base_url/models/密钥/anthropic
    端点）；
    新条目按导入默认 + B 导入分类：kind=cloud / source=if-import /
    ingress={openai:true, anthropic:true}（声明恒 true）；云条目 enabled=true，
    引擎条目（回环端点）enabled=false + note 标注来源机器（source_host 由 apply
    传入，操作者声明——快照本身无主机名）。源带 anthropic_base 的新条目落双端点
    binding（/v1 已剥离）。任一 revision 冲突 → RevisionConflict（调用方重试）。
    既有 unbound 档案（无本机 binding）原样保留（终审 I9）。凭据槽位写在双 CAS
    全部成功之后（终审 I7——任一域冲突不得碰活跃凭据）。"""
    amb = config.case_collisions(cur)
    if amb:
        raise ImportSourceError(f"导入结果 id 大小写歧义（secrets 槽位互撞风险）：{amb}")
    profs, bnds = {}, {}
    slot_writes: list[tuple[str, str]] = []
    for pid, e in cur.items():
        api_key = e.get("api_key") or ""
        if "_prof" in e:
            prof = dict(e["_prof"])
            bnd = dict(e["_bnd"])
            if not bnd:
                # 终审 I9：既有 unbound 档案（可携域在、本机无 binding）原样保留——
                # 全量重序化不得因无端点拒绝无关导入，也不得替它造 binding
                profs[pid] = prof
                continue
        else:
            engine = e.get("category") == "engine"
            if engine:
                src = f"来源：{source_host}；" if source_host else "来源机未标注；"
                note = f"IF 本地引擎（{src}端点为源机回环，目标机需引擎或转发在位）"
            else:
                note = ""
            prof = {"kind": "cloud", "credential_ref": None,
                    "ingress": {"openai": True, "anthropic": True},
                    "enabled": not engine, "source": "if-import", "note": note}
            keep = e.get("_keep")
            if isinstance(keep, dict):
                # 终审 I8：内容变化的 overwrite 回填管理员态（源管不到的字段）
                if isinstance(keep.get("enabled"), bool):
                    prof["enabled"] = keep["enabled"]
                if keep.get("source") in ("builtin", "if-import", "user"):
                    prof["source"] = keep["source"]
                if isinstance(keep.get("note"), str):
                    prof["note"] = keep["note"]
                ing = keep.get("ingress")
                if isinstance(ing, dict) and isinstance(ing.get("openai"), bool) \
                        and isinstance(ing.get("anthropic"), bool):
                    prof["ingress"] = ing
                # S5b #4：default_route 是 gateway 自有管理员态（D4 裸名解析
                # tier2）——重导入原样保留，与 enabled/ingress 同判
                if isinstance(keep.get("default_route"), bool):
                    prof["default_route"] = keep["default_route"]
            bnd = {"host_scope": "this-host"}
        prof["models"] = list(e.get("models") or [])
        bnd["openai_base_url"] = e.get("base_url") or ""
        if not bnd["openai_base_url"]:
            raise ImportSourceError(f"binding openai_base_url 为空：{pid}")
        if "_prof" in e:
            if e.get("anthropic_native") and not bnd.get("anthropic_base_url"):
                bnd["anthropic_base_url"] = bnd["openai_base_url"]
        elif e.get("anthropic_base"):
            bnd["anthropic_base_url"] = e["anthropic_base"]
        elif e.get("anthropic_native"):
            bnd["anthropic_base_url"] = bnd["openai_base_url"]
        ref = prof.get("credential_ref")
        if api_key:
            if not isinstance(ref, str) or not config.secret_ref_valid(ref) \
                    or ref.startswith("keys/"):
                # 安全评审 #7：凭据命名空间隔离——keys/ 是网关鉴权域，导入写
                # 路径一律落 upstreams/ 本域槽位（既有污染一并消毒）
                ref = f"upstreams/{pid}"
            slot_writes.append((ref, api_key))
            prof["credential_ref"] = ref
        else:
            prof["credential_ref"] = None
        profs[pid] = prof
        bnds[pid] = bnd
    # 块4 T5 步骤4（B4-1）：导入 apply 路径守卫收口——D6 跨 profile 同名模型
    # 与 I3 fabric- 命名空间互斥，与 profiles PUT 同语义 fail-closed；
    # 守卫先于 CAS 写（任一命中零写入，凭据槽位写在其后亦不触达）。
    guard_issues = (config._cross_profile_model_conflicts(profs)
                    + config._fabric_namespace_conflicts(profs, "profile"))
    if guard_issues:
        raise ImportConflict("导入将产生模型命名冲突（fail-closed）",
                             [{"kind": "guard", "name": i} for i in guard_issues])
    config.write_profiles(root, profs, profs_expected)
    config.write_bindings(root, bnds, bnds_expected)
    # 终审 I7：凭据槽位写在双 CAS 全过之后——profiles 或 bindings 任一域冲突
    # （含重试后仍失败）都不得碰活跃凭据；同值幂等，轮换值此刻才生效
    for ref, value in slot_writes:
        config.write_secret(root, ref, value)


def preview(root, source):
    """只读预览：候选 upstream（无密钥值）+ keys 元数据 + 冲突 + 不可解析/无效/停用清单。"""
    records, skipped, invalid, keys, unparseable, fp = _load(source)
    af = _af_merged_view(root)
    engines = config.read_engines(root)["engines"]
    rows, conflicts = _analyze_views(af, engines, records)
    return {"source_fingerprint": fp, "upstreams": rows, "keys": keys,
            "conflicts": conflicts, "unparseable": unparseable,
            "invalid": invalid, "skipped": skipped}


def _state_load(state_path):
    try:
        return json.loads(state_path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}


def _state_write(state_path, payload):
    """状态账本原子替换（终审 I9：不做截断式写入）。

    终审修复：临时件按 pid+时间唯一命名（旧固定 .tmp 的孤儿——replace 失败/
    进程被杀——会把后续写入永久挡在 O_EXCL 上）；失败即清理临时件。"""
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_name(f"{state_path.name}.tmp-{os.getpid()}-{time.time_ns()}")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(payload, ensure_ascii=False, indent=1))
        except BaseException:
            tmp.unlink(missing_ok=True)  # 失败不留半写临时件
            raise
        os.replace(tmp, state_path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _content_current(root, records):
    """目标内容复核：所有候选（含 AF 专有字段等价）都已在位 → True（noop 依据）。"""
    cur = _af_merged_view(root)
    for rec in records:
        pid = config.derive_profile_id(rec["name"])
        base = _af_base_url(rec["openai_base"])
        if not _record_equal(cur.get(pid), base, rec["api_key"], rec["models"],
                             _af_base_url(rec.get("anthropic_base") or "")):
            return False
    return True


def apply(root, source, confirmed=False, overwrite=False, expected_fingerprint=None,
          source_host=None):
    """确认后 CAS 写入 AF 根（仅 upstreams 域；keys 域绝不写入）。

    - confirmed=false → ImportConfirmationRequired（端点 400）。
    - invalid / unparseable → ImportSourceError（端点 400）。
    - expected_fingerprint 绑定预览：与源现状不符 → ImportSourceError（端点 400）。
    - source_host 操作者声明来源机器（快照无主机名）→ 引擎条目 note 标注。
    - 引擎冲突 → ImportConflict（端点 409，overwrite 不可旁路）。
    - upstream 冲突未 overwrite → ImportConflict（端点 409）。
    - S5b #7：裸名路由胜者将被静默改派 → ImportConflict（端点 409）；
      overwrite=true = 操作者显式接受本次目的地变化。
    - 同指纹且目标内容复核一致 → noop（skipped=全部记录名：内容均已在位）；
      目标缺项 → 真导入。
    """
    if not confirmed:
        raise ImportConfirmationRequired("缺少 confirmed=true 显式确认")
    records, _skipped, invalid, keys, unparseable, fp = _load(source)
    if unparseable:
        raise ImportSourceError("源不可解析: "
                                + json.dumps(unparseable, ensure_ascii=False))
    if invalid:
        raise ImportSourceError("源含无效 provider: "
                                + json.dumps(invalid, ensure_ascii=False))
    if expected_fingerprint is not None and expected_fingerprint != fp:
        raise ImportSourceError("预览指纹与源现状不符（stale preview，请重新预览）")
    # 安全评审 #5：source_host 在 importer 层自验（HTTP 层之外的直接库调用方同受约束）
    if source_host is not None and (not isinstance(source_host, str)
                                    or not source_host or len(source_host) > 100
                                    or any(ord(c) < 32 for c in source_host)):
        raise ImportSourceError("source_host 非法（≤100 字符且无控制字符）")

    state_path = Path(root) / "data" / "import_state.json"
    if state_path.exists():
        prev = _state_load(state_path)
        if (prev.get("source_fingerprint") == fp and prev.get("status") == "applied"
                and _content_current(root, records)):
            return {"status": "noop", "imported_upstreams": [],
                    "skipped": sorted(rec["name"] for rec in records),
                    "fingerprint": fp, "applied_at": prev.get("applied_at"),
                    "keys": keys}

    imported, skipped = [], []
    for _ in range(3):
        imported, skipped = [], []  # 累加器逐次重置（终审 I6）
        # 冲突判定绑定被提交的 revision：当次读到的视图内分析（两域同查）
        profs_rev = config.read_profiles(root)["revision"]
        bnds_rev = config.read_bindings(root)["revision"]
        cur_view = _af_merged_view(root)
        engines = config.read_engines(root)["engines"]
        _, conflicts = _analyze_views(cur_view, engines, records)
        engine_conflicts = [c for c in conflicts if c["kind"] == "engine"]
        if engine_conflicts:
            raise ImportConflict("引擎模型冲突（fail-closed，不可 overwrite）",
                                 engine_conflicts)
        upstream_conflicts = [c for c in conflicts if c["kind"] == "upstream"]
        if upstream_conflicts and not overwrite:
            raise ImportConflict("存在同名冲突且未指定 overwrite", upstream_conflicts)
        # S5b #7：裸名路由胜者守卫——胜者被改派 → fail-closed（incumbent 保持
        # 到显式改派）；overwrite=true = 操作者对本次目的地变化的显式接受
        #（显式改派的正规路径是 profiles default_route）。
        route_conflicts = [c for c in conflicts if c["kind"] == "route"]
        if route_conflicts and not overwrite:
            raise ImportConflict("导入将改变裸名路由胜者（fail-closed；"
                                 "overwrite=显式接受，或先显式 default_route 改派）",
                                 route_conflicts)
        cur = dict(cur_view)
        for rec in records:
            name = rec["name"]
            pid = config.derive_profile_id(name)
            existing = cur.get(pid)
            base = _af_base_url(rec["openai_base"])
            if _record_equal(existing, base, rec["api_key"], rec["models"],
                             _af_base_url(rec.get("anthropic_base") or "")):
                skipped.append(name)  # 同内容幂等，不重写
                continue
            imported.append(name)
            cur[pid] = _candidate_for(rec, existing)
        try:
            _write_af_upstreams(root, cur, profs_rev, bnds_rev,
                                source_host=source_host)
            break
        except config.RevisionConflict:
            continue  # 重试：对下个 revision 重分析
    else:
        raise ImportSourceError("upstreams CAS 争用（重试 3 次未成功）")

    applied_at = config.now_iso()
    _state_write(state_path, {
        "source_fingerprint": fp, "status": "applied", "applied_at": applied_at,
        "imported_upstreams": imported, "skipped": skipped,
        "keys_note": keys.get("note", "")})
    return {"status": "applied", "imported_upstreams": imported,
            "skipped": skipped, "fingerprint": fp, "applied_at": applied_at,
            "keys": keys}


# ---------- 0.1.8 ④：导入第二批 —— 观测数据域 / 已装能力包清单域 ----------
# 语义（delivery §2/0.1.8）：metadata-only 转换导入 —— 只读预览（无密钥值、无原始行）
# → 显式确认 → 写 AF 台账；绝不把 IF 原始行写进 AF 根，keys 域绝不写入。



# ---------- 0.1.8 ④：导入第二批 —— 观测数据域 / 已装能力包清单域 ----------
# 语义（delivery §2/0.1.8）：metadata-only 转换导入 —— 只读预览（无密钥值、无原始行）
# → 显式确认 → 写 AF 台账；绝不把 IF 原始行写进 AF 根，keys 域绝不写入。
# SQLite 一律走「字节快照 → 0700 私有临时目录 → 原生打开」（_scan_keys 同型，安全
# 评审裁决）：不用 URI 拼源路径、不追随源 sidecar、WAL 帧一并快照，指纹 = 内容摘要。

IMPORT_DOMAINS: tuple[str, ...] = ("config", "observability", "packs")

_OBS_MODELS_CAP = 200
_OBS_MODEL_NAME_MAX = 256


_OBS_MEMBER_MAX = 8 << 30  # 单成员快照上限（现网 40 万行级 ≈ 百 MB，上限留量）
# JSON 成员（token-stats.json / packs/state.json）是台账级小文件：独立收紧上限，
# 避免 8GiB 快照上限成为 json.loads 峰值内存口子（安全复审⑤）。
_OBS_JSON_MAX = 64 << 20


def _read_bound(path: Path, *, max_bytes: int | None = None) -> bytes:
    """单次 O_NOFOLLOW 打开读全部字节（TOCTOU 收口）；仅常规文件；读中持续
    计数超限即拒（文件增长不可绕过）。max_bytes 缺省用 _OBS_MEMBER_MAX。

    O_NONBLOCK（终审 I6）：成员在校验与打开之间被换成 FIFO 时不阻塞——
    常规文件不受影响，FIFO/非常规文件由 fstat 校验拒收。"""
    cap = _OBS_MEMBER_MAX if max_bytes is None else max_bytes
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ImportSourceError(f"源成员非常规文件: {path.name}")
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                return b"".join(chunks)
            total += len(chunk)
            if total > cap:
                raise ImportSourceError(
                    f"源成员超过快照上限（{cap} 字节）")
            chunks.append(chunk)
    finally:
        os.close(fd)


def _copy_member(src: Path, dst: Path) -> str:
    """单成员有界流式复制（常规文件校验 + 计数上限）→ 内容 sha256。"""
    hasher = hashlib.sha256()
    total = 0
    with open(src, "rb",
              opener=lambda p, f: os.open(p, f | getattr(os, "O_NOFOLLOW", 0)
                                          | getattr(os, "O_NONBLOCK", 0))) as fin, \
            open(dst, "wb") as fout:
        if not stat.S_ISREG(os.fstat(fin.fileno()).st_mode):
            raise ImportSourceError(f"源成员非常规文件: {src.name}")
        while True:
            chunk = fin.read(1 << 20)
            if not chunk:
                break
            total += len(chunk)
            if total > _OBS_MEMBER_MAX:
                raise ImportSourceError(
                    f"源成员超过快照上限（{_OBS_MEMBER_MAX} 字节）")
            hasher.update(chunk)
            fout.write(chunk)
    return hasher.hexdigest()


def _stage_sqlite(db_path: Path):
    """源库 + -wal 字节快照 → 0700 私有临时目录。

    staged WAL 落在 SQLite 期望的文件名旁（未 checkpoint 的已提交帧随快照
    恢复，R3 评审②）；各成员独立命名摘要；任何失败（含复制中途）清理临时
    目录后上抛（R3 评审④）。返回 (tmpdir, staged_db_path, {成员名: 摘要})。"""
    tmpdir = Path(tempfile.mkdtemp(prefix="af-import-obs-"))
    try:
        os.chmod(tmpdir, 0o700)
        digests = {}
        staged = tmpdir / "snapshot.db"
        digests[db_path.name] = _copy_member(db_path, staged)
        wal = db_path.with_name(db_path.name + "-wal")
        if wal.is_symlink():
            # 终审 I6：sidecar 符号链接必须拒收——当缺席处理 = 静默缺行
            raise ImportSourceError(f"源成员为符号链接（fail-closed）: {wal.name}")
        if wal.is_file():
            digests[wal.name] = _copy_member(wal, tmpdir / "snapshot.db-wal")
        return tmpdir, staged, digests
    except BaseException:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise


def _verify_snapshot(db_path: Path, digests: dict) -> None:
    """快照一致性复核（终审 I2）：暂存完成后重读源成员比对摘要。

    main/wal 独立读取窗口内源 checkpoint/轮转会让配对副本各自成立却合不成
    同一时刻的库——复核不一致即拒收（宁可让操作者重试，不静默缺行）。"""
    for name, want in digests.items():
        member = db_path.with_name(name)
        try:
            blob = _read_bound(member)
        except OSError as exc:
            raise ImportSourceError(f"源成员复核不可读: {name}: {exc}") from exc
        if hashlib.sha256(blob).hexdigest() != want:
            raise ImportSourceError("源在读取期间变化（快照不一致，请重新预览）")


def _content_fingerprint(parts: dict) -> str:
    """{name: digest_hex} → 域指纹（内容摘要级，preview↔apply 绑定）。"""
    payload = json.dumps(sorted(parts.items()), separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _load_observability(source) -> dict:
    """观测源读取：字节快照 → 私有目录 SQL 聚合（Python 不逐行装载）。

    返回 {request_log, power, token_stats, security, partial, fingerprint, files}；
    源不可解析/库损坏/成员符号链接 → ImportSourceError。"""
    source = Path(source)
    if not source.is_dir():
        raise ImportSourceError(f"源目录不存在: {source}")
    digests: dict = {}
    partial: list[str] = []
    request_log = None
    power = None
    token_stats = None

    db_path = source / "request_log.db"
    if db_path.is_file():
        tmpdir = None
        try:
            tmpdir, staged, mem_digests = _stage_sqlite(db_path)
            digests.update(mem_digests)
            _verify_snapshot(db_path, mem_digests)
            con = sqlite3.connect(str(staged))
            try:
                if hasattr(con, "setlimit"):
                    # 引擎级值长度上限（安全评审：聚合输入界的第二条防线）
                    con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1 << 20)
                tables = {r[0] for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                if "request_log" not in tables:
                    raise ImportSourceError("request_log.db 缺少 request_log 表")
                if con.execute("SELECT EXISTS(SELECT 1 FROM request_log"
                               " WHERE length(model) > ?)",
                               (_OBS_MODEL_NAME_MAX,)).fetchone()[0]:
                    raise ImportSourceError(
                        f"模型名超长（>{_OBS_MODEL_NAME_MAX} 字符），拒绝聚合（fail-closed）")
                rows, first_ts, last_ts = con.execute(
                    "SELECT COUNT(*), MIN(ts), MAX(ts) FROM request_log").fetchone()
                model_rows = con.execute(
                    "SELECT model, COUNT(*), COALESCE(SUM(tokens_in),0),"
                    " COALESCE(SUM(tokens_in_cached),0), COALESCE(SUM(tokens_out),0)"
                    " FROM request_log GROUP BY model ORDER BY 2 DESC, 1 LIMIT ?",
                    (_OBS_MODELS_CAP + 1,)).fetchall()
                if "device_power_samples" in tables or "gpu_power_samples" in tables:
                    bounds = []
                    counts = []
                    for table in ("device_power_samples", "gpu_power_samples"):
                        if table not in tables:
                            counts.append(0)
                            continue
                        n, lo, hi = con.execute(
                            f"SELECT COUNT(*), MIN(ts), MAX(ts) FROM {table}").fetchone()
                        counts.append(n)
                        bounds += [v for v in (lo, hi) if v is not None]
                    power = {"device_rows": counts[0], "gpu_rows": counts[1],
                             "first_ts": min(bounds) if bounds else None,
                             "last_ts": max(bounds) if bounds else None}
            except sqlite3.Error as exc:
                raise ImportSourceError(f"源观测库不可读: {exc}") from exc
            finally:
                con.close()
        except OSError as exc:
            raise ImportSourceError(f"源观测库不可读: {exc}") from exc
        finally:
            if tmpdir is not None:
                shutil.rmtree(tmpdir, ignore_errors=True)
        models = [{"model": m, "requests": c, "tokens_in": ti,
                   "tokens_in_cached": tic, "tokens_out": to}
                  for m, c, ti, tic, to in model_rows]
        truncated = len(models) > _OBS_MODELS_CAP
        request_log = {"rows": rows, "first_ts": first_ts, "last_ts": last_ts,
                       "truncated": truncated, "models": models[:_OBS_MODELS_CAP]}

    ts_path = source / "token-stats.json"
    if ts_path.is_file():
        if ts_path.is_symlink():
            raise ImportSourceError("源成员为符号链接（fail-closed）: token-stats.json")
        try:
            blob = _read_bound(ts_path, max_bytes=_OBS_JSON_MAX)
        except OSError as exc:
            raise ImportSourceError(f"token-stats.json 不可读: {exc}") from exc
        digests["token-stats.json"] = hashlib.sha256(blob).hexdigest()
        try:
            doc = json.loads(blob.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ImportSourceError(f"token-stats.json 不可解析: {exc}") from exc
        if not isinstance(doc, dict):
            raise ImportSourceError("token-stats.json 形态非法（顶层须为对象）")
        days: set = set()
        for by_date in doc.values():
            if isinstance(by_date, dict):
                days.update(by_date.keys())
        token_stats = {"sources": sorted(str(k) for k in doc), "days": len(days)}

    # PR-61 评审 #2（2026-12-04 用户裁定）：security.db 纳入观测数据域随转换导入——
    # metadata 转换（计数/可迁移性声明），keys 域绝不写入的例外语义与 0.1.6 一致。
    sec_main = source / "security.db"
    sec_wal = source / "security.db-wal"
    main_blob = None
    wal_blob = None
    if sec_main.is_file():
        if sec_main.is_symlink():
            raise ImportSourceError("源成员为符号链接（fail-closed）: security.db")
        if sec_wal.is_symlink():
            # 终审 I6：sidecar 符号链接拒收（不当缺席）
            raise ImportSourceError("源成员为符号链接（fail-closed）: security.db-wal")
        try:
            # 终审 I5a：密钥库是台账级小文件——用 _OBS_JSON_MAX 收紧，
            # 8GiB 快照上限不构成其在内存装配的口子
            main_blob = _read_bound(sec_main, max_bytes=_OBS_JSON_MAX)
            if sec_wal.is_file():
                wal_blob = _read_bound(sec_wal, max_bytes=_OBS_JSON_MAX)
        except OSError as exc:
            raise ImportSourceError(f"security.db 不可读: {exc}") from exc
        digests["security.db"] = hashlib.sha256(main_blob).hexdigest()
        if wal_blob is not None:
            digests["security.db-wal"] = hashlib.sha256(wal_blob).hexdigest()
        # 终审 I2/I5b：main/wal 独立读取的窗口复核 + 损坏库翻译为 400
        try:
            main_again = _read_bound(sec_main, max_bytes=_OBS_JSON_MAX)
        except OSError as exc:
            raise ImportSourceError(f"security.db 不可读: {exc}") from exc
        if hashlib.sha256(main_again).hexdigest() != digests["security.db"]:
            raise ImportSourceError("源在读取期间变化（快照不一致，请重新预览）")
    try:
        security = _scan_keys(main_blob, wal_blob)
    except (sqlite3.Error, ValueError) as exc:
        raise ImportSourceError(f"security.db 不可解析: {exc}") from exc
    security["present"] = main_blob is not None

    if request_log is None and token_stats is None:
        raise ImportSourceError(
            "源缺少观测数据（request_log.db 与 token-stats.json 均缺席）")
    if request_log is None:
        partial.append("request_log.db 缺席（无请求历史可聚合）")
    elif power is None:
        partial.append("功耗时序缺席（device_power_samples/gpu_power_samples 无数据）")
    if token_stats is None:
        partial.append("token-stats.json 缺席")
    return {"request_log": request_log, "power": power, "token_stats": token_stats,
            "security": security, "partial": partial,
            "fingerprint": _content_fingerprint(digests), "files": sorted(digests)}


def preview_observability(root, source) -> dict:
    """观测域只读预览：聚合 metadata + 既有台账（previous），无密钥值、无原始行。"""
    obs = _load_observability(source)
    previous = _state_load(Path(root) / "data" / "import_observability.json")
    return {"domain": "observability", "source_fingerprint": obs["fingerprint"],
            "request_log": obs["request_log"], "power": obs["power"],
            "token_stats": obs["token_stats"], "security": obs["security"],
            "partial": obs["partial"],
            "previous": previous.get("status") == "applied" and previous or None}


def _obs_summary(obs: dict) -> dict:
    """台账/响应共用的 metadata 汇总（无原始行）。"""
    rl = obs.get("request_log") or {}
    pw = obs.get("power") or {}
    tk = obs.get("token_stats") or {}
    return {"rows": rl.get("rows", 0), "device_rows": pw.get("device_rows", 0),
            "gpu_rows": pw.get("gpu_rows", 0), "days": tk.get("days", 0)}


def apply_observability(root, source, confirmed=False, expected_fingerprint=None) -> dict:
    """确认后写观测域 metadata 台账（metadata-only：不碰 AF 现存配置与数据）。

    - confirmed=false → ImportConfirmationRequired（端点 400）。
    - 源不可解析 → ImportSourceError（端点 400）。
    - expected_fingerprint 绑定预览（内容摘要）：与源现状不符 → ImportSourceError。
    - 同指纹且台账 status=applied → noop（无副本写入）。
    - 无冲突概念（不写 config stores），不接 ImportConflict。
    """
    if not confirmed:
        raise ImportConfirmationRequired("缺少 confirmed=true 显式确认")
    obs = _load_observability(source)
    fp = obs["fingerprint"]
    if expected_fingerprint is not None and expected_fingerprint != fp:
        raise ImportSourceError("预览指纹与源现状不符（stale preview，请重新预览）")

    state_path = Path(root) / "data" / "import_observability.json"
    summary = _obs_summary(obs)
    if state_path.exists():
        prev = _state_load(state_path)
        if prev.get("source_fingerprint") == fp and prev.get("status") == "applied":
            return {"status": "noop", "fingerprint": fp,
                    "applied_at": prev.get("applied_at"),
                    "summary": prev.get("summary", summary)}

    applied_at = config.now_iso()
    # 终审 I3：台账保全部转换元数据（时间范围/模型聚合/token 源/migratable 声明）
    # ——源不可用后操作者仍持有确认过的聚合。规模有界（模型 ≤200、名 ≤256）。
    _state_write(state_path, {
        "domain": "observability", "source_fingerprint": fp,
        "status": "applied", "applied_at": applied_at,
        "summary": summary, "partial": obs["partial"],
        "request_log": obs["request_log"], "power": obs["power"],
        "token_stats": obs["token_stats"], "security": obs["security"]})
    return {"status": "applied", "fingerprint": fp, "applied_at": applied_at,
            "summary": summary}


# ---------- 已装能力包清单域：只读 packs/state.json → catalog 比对处置 ----------
# 红线（delivery §2/0.1.8 ②）：不搬权重、不复制 runtime、不写 engines.json/keys。

_PACKS_STATE_RELPATH = ("packs", "state.json")
_GUIDE_IN_CATALOG = "AF catalog 已有条目，可在 AF 侧 packs 安装"
_GUIDE_NOT_IN_CATALOG = "AF catalog 无对应条目，已记录待补（真实 catalog 落地后可装）"
_GUIDE_RECORDED_ONLY = "；IF 侧未完成安装，仅记录"


def _af_catalog_ids() -> set:
    try:
        return {c["pack_id"] for c in packs_mod.load_catalog() if c.get("pack_id")}
    except (ValueError, OSError, KeyError) as exc:
        raise ImportSourceError(f"AF 包目录不可读（fail-closed）: {exc}") from exc


def _pack_rows(state: dict) -> tuple:
    """state.json → (packs 预览行, catalog_match 处置行)。诊断串有界（≤200 字符）。

    终审 I7：记录先校验再投影——非对象条目/非法 pack_id/标量字段类型不符
    一律 400 拒收（不得静默跳成空导入，不得在排序/比对处炸出 500）。"""
    packs = []
    matches = []
    catalog_ids = _af_catalog_ids()
    for pid, rec in state.items():
        if not isinstance(rec, dict):
            raise ImportSourceError(f"packs/state.json 记录形态非法（{pid}）")
        pack_id = rec.get("pack_id", pid)
        if not isinstance(pack_id, str) or not pack_id:
            raise ImportSourceError(f"packs/state.json pack_id 非法（{pid}）")
        for field in ("pack_version", "status", "stage", "installed_at"):
            val = rec.get(field)
            if val is not None and not isinstance(val, str):
                raise ImportSourceError(
                    f"packs/state.json 字段 {field} 类型非法（{pack_id}）")
        ownership = rec.get("ownership")
        err = rec.get("error")
        if err is not None and not isinstance(err, str):
            raise ImportSourceError(f"packs/state.json error 字段类型非法（{pack_id}）")
        gpu_devices = None
        if isinstance(ownership, dict) and ownership.get("gpu_devices") is not None:
            devices = ownership["gpu_devices"]
            if not isinstance(devices, list):
                raise ImportSourceError(
                    f"packs/state.json ownership.gpu_devices 类型非法（{pack_id}）")
            gpu_devices = [str(d) for d in devices]  # 线格式稳定（终审 I7 顺带）
        packs.append({
            "pack_id": pack_id,
            "pack_version": rec.get("pack_version"),
            "status": rec.get("status"),
            "stage": rec.get("stage"),
            "installed_at": rec.get("installed_at"),
            "gpu_devices": gpu_devices,
            "error": str(err)[:200] if err else None,
        })
        installed = rec.get("status") == "installed"
        in_catalog = pack_id in catalog_ids
        guidance = _GUIDE_IN_CATALOG if in_catalog else _GUIDE_NOT_IN_CATALOG
        if not installed:
            guidance += _GUIDE_RECORDED_ONLY
        matches.append({"pack_id": pack_id,
                        "in_af_catalog": in_catalog, "guidance": guidance})
    packs.sort(key=lambda r: r["pack_id"])
    matches.sort(key=lambda r: r["pack_id"])
    return packs, matches


def _load_packs_state(source) -> tuple:
    """IF 根 packs/state.json 单次有界读取 → (state, 内容摘要指纹)。

    解析与指纹绑定同一份字节（安全评审：确认绑定被解析的内容）。"""
    source = Path(source)
    state_path = source.joinpath(*_PACKS_STATE_RELPATH)
    if not state_path.is_file():
        raise ImportSourceError(
            f"源缺少已装包清单: {state_path.name}（packs/state.json）")
    if state_path.parent.is_symlink():
        # 终审 I6：O_NOFOLLOW 只护末段——packs/ 目录本身为链接时越界读源外文件
        raise ImportSourceError("源成员为符号链接（fail-closed）: packs/")
    if state_path.is_symlink():
        raise ImportSourceError("源成员为符号链接（fail-closed）: packs/state.json")
    try:
        blob = _read_bound(state_path, max_bytes=_OBS_JSON_MAX)
    except OSError as exc:
        raise ImportSourceError(f"packs/state.json 不可读: {exc}") from exc
    try:
        state = json.loads(blob.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ImportSourceError(f"packs/state.json 不可解析: {exc}") from exc
    if not isinstance(state, dict):
        raise ImportSourceError("packs/state.json 形态非法（顶层须为对象）")
    return state, hashlib.sha256(blob).hexdigest()


def preview_packs(root, source) -> dict:
    """包清单域只读预览：已装包 id/版本/status/GPU ownership + catalog 比对处置。"""
    state, fp = _load_packs_state(source)
    packs, matches = _pack_rows(state)
    previous = _state_load(Path(root) / "data" / "import_packs.json")
    return {"domain": "packs", "source_fingerprint": fp, "packs": packs,
            "catalog_match": matches,
            "previous": previous.get("status") == "applied" and previous or None}


def apply_packs(root, source, confirmed=False, expected_fingerprint=None) -> dict:
    """确认后写包清单处置台账（不触碰权重/runtime/engines.json）。"""
    if not confirmed:
        raise ImportConfirmationRequired("缺少 confirmed=true 显式确认")
    state, fp = _load_packs_state(source)
    if expected_fingerprint is not None and expected_fingerprint != fp:
        raise ImportSourceError("预览指纹与源现状不符（stale preview，请重新预览）")

    state_path = Path(root) / "data" / "import_packs.json"
    packs, matches = _pack_rows(state)
    summary = {"packs": len(packs),
               "installed": sum(1 for p in packs if p["status"] == "installed")}
    if state_path.exists():
        prev = _state_load(state_path)
        if prev.get("source_fingerprint") == fp and prev.get("status") == "applied":
            return {"status": "noop", "fingerprint": fp,
                    "applied_at": prev.get("applied_at"),
                    "summary": prev.get("summary", summary)}

    applied_at = config.now_iso()
    _state_write(state_path, {
        "domain": "packs", "source_fingerprint": fp, "status": "applied",
        "applied_at": applied_at, "summary": summary,
        "packs": packs, "catalog_match": matches})
    return {"status": "applied", "fingerprint": fp, "applied_at": applied_at,
            "summary": summary}
