#!/usr/bin/env python3
"""P0-3 parity 比对器（G3 验收：抽取前后同一合成请求矩阵逐字同）。

用法：p03-parity-compare.py <runA_dir> <runB_dir>
run 目录布局（编排器产出）：
  <run>/cases/<TAG>.status / <TAG>.body   每请求状态码+响应体原文
  <run>/upstream.jsonl                     记录桩上游收到的 {method,path,body}
  <run>/root-files.txt                     副作用快照清单（相对路径）
  <run>/root/<相对路径>                    副作用文件原文

归一（掩码清单，plan §3——报告单列原则：掩码外零差异才算 PASS）：
- JSON 值按键掩码：*_ms / latency* / elapsed* / pid / port / *fingerprint* /
  discovered_at / created_at / updated_at / expires_at / token；
- 字符串值按模式掩码：UUID、16+ 位 hex、ISO8601 时间戳；
- 非 JSON 文本（SSE 等）：逐行套用同一正则掩码；
- JSON 归一后 canonical dumps（排序键）再比对；二进制文件比 raw sha256（名称单列）。
exit 0=全同；非 0=差异格数。
"""
import hashlib
import json
import re
import sys
from pathlib import Path

KEY_NUM = re.compile(
    r"^(.*_ms|latency.*|elapsed.*|duration.*|pid|port|.*fingerprint.*|"
    r"discovered_at|created_at|updated_at|expires_at|token|instance)$")
RE_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
                     re.I)
RE_HEX = re.compile(r"^[0-9a-f]{16,}$", re.I)
RE_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}")
RE_CFG_VER = re.compile(r"cfg-[0-9a-f]{8}")  # 实例 id（启动随机）渗入复合值段
MASK = "<masked>"


def mask_value(v):
    if isinstance(v, str):
        if RE_UUID.match(v) or RE_HEX.match(v) or RE_ISO.match(v):
            return MASK
        return RE_CFG_VER.sub("cfg-<inst>", v)
    return v


def walk(o):
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            if KEY_NUM.match(str(k)):
                out[k] = MASK
            else:
                out[k] = walk(v)
        return out
    if isinstance(o, list):
        return [walk(x) for x in o]
    return mask_value(o)


RE_HEX_IN = re.compile(r"[0-9a-f]{16,}", re.I)
RE_ISO_IN = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})?")


def mask_text(s):
    s = RE_ISO_IN.sub(MASK, s)
    s = RE_HEX_IN.sub(MASK, s)
    return s


def canon_body(raw: bytes):
    """→ (kind, canonical_str)。kind: json|text|binary"""
    try:
        return "json", json.dumps(walk(json.loads(raw)), sort_keys=True,
                                  ensure_ascii=False)
    except (ValueError, UnicodeDecodeError):
        pass
    try:
        return "text", mask_text(raw.decode("utf-8"))
    except UnicodeDecodeError:
        return "binary", hashlib.sha256(raw).hexdigest()


def norm_upstream(path: Path):
    rows = []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        rows.append((r["method"], r["path"],
                     canon_body(r["body"].encode())[1]))
    return rows


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--hash":
        kind, canon = canon_body(Path(sys.argv[2]).read_bytes())
        print(hashlib.sha256((kind + "\n" + canon).encode()).hexdigest())
        return
    a, b = Path(sys.argv[1]), Path(sys.argv[2])
    fails = []

    # 1) 请求矩阵逐格
    ca = {p.stem: p for p in (a / "cases").glob("*.status")}
    cb = {p.stem: p for p in (b / "cases").glob("*.status")}
    for tag in sorted(set(ca) | set(cb)):
        sa = ca[tag].read_text().strip() if tag in ca else "<missing>"
        sb = cb[tag].read_text().strip() if tag in cb else "<missing>"
        ka, kb = "json?", "?"
        if sa == sb and tag in ca:
            ka, ca_norm = canon_body((a / "cases" / (tag + ".body")).read_bytes())
            kb, cb_norm = canon_body((b / "cases" / (tag + ".body")).read_bytes())
            if ca_norm != cb_norm:
                fails.append(f"case {tag}: body differs ({ka})")
                continue
        if sa != sb:
            fails.append(f"case {tag}: status {sa} != {sb}")
            continue
        print(f"PASS {tag} ({sa}, {ka})")

    # 2) 上游收到的请求序列
    ua, ub = norm_upstream(a / "upstream.jsonl"), norm_upstream(b / "upstream.jsonl")
    if ua != ub:
        for i in range(max(len(ua), len(ub))):
            x = ua[i] if i < len(ua) else "<missing>"
            y = ub[i] if i < len(ub) else "<missing>"
            if x != y:
                fails.append(f"upstream[{i}]: {x} != {y}")
    else:
        print(f"PASS upstream ({len(ua)} rows)")

    # 3) 副作用快照（root 文件清单：每行 "<sha256> <relpath>"，哈希=归一后内容）
    def load_files(run: Path):
        out = {}
        for ln in (run / "root-files.txt").read_text().splitlines():
            if ln.strip():
                h, name = ln.split(" ", 1)
                out[name] = h
        return out

    fa, fb = load_files(a), load_files(b)
    for name in sorted(set(fa) | set(fb)):
        ha, hb = fa.get(name), fb.get(name)
        if ha is None or hb is None:
            fails.append(f"side-effect {name}: present only in "
                         f"{'A' if hb is None else 'B'}")
        elif ha != hb:
            kind = "json/text(normalized)" if (a / "root" / name).exists() else "binary"
            fails.append(f"side-effect {name}: content differs ({kind})")
    if not any(f.startswith("side-effect") for f in fails) and fa:
        print(f"PASS side-effects ({len(fa)} files)")

    if fails:
        print("PARITY FAIL (%d)" % len(fails))
        for f in fails:
            print("  " + f)
        sys.exit(len(fails))
    print("PARITY PASS")


if __name__ == "__main__":
    main()
