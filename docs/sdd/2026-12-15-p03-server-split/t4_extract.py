#!/usr/bin/env python3
"""P0-3 T4 一次性抽取变换：server.py → pools_http.py（证据脚本，跑一次入档）。

搬移（AST 定界，T3 同款含装饰器吞并+dedent）：
- Handler 方法：C/B-E 块（_handle_put_pools.._handle_pool_inference 全族+引擎运行
  态辅助）+模块级 pools helper/常量（_POOL_* 常量、_pool_no_eligible_message、
  _affected_pools_for_models、_POOL_COOLDOWNS 盒）
- 改写（injection-ledger）：root/mgr/_quota_store→self.deps.X；
  _ADMIN_WRITE_LOCK→self.deps._ADMIN_WRITE_LOCK；
  _pool_error_json 留守（shared-pools 信封，留守方法引用）——搬移方法内若调用
  self._pool_error_json 经 mixin 继承解析 ✓（留在 Handler）
- 不变量：禁止本模块 import server；跨域（_cloud_credential/apply_upstream_auth/
  _split_source_address）经 self. 或 from .cloud_handlers import
"""
import ast
import sys
import textwrap
from pathlib import Path

SRC = Path("packages/product/gateway/atlasfabric_gateway/server.py")
DST = Path("packages/product/gateway/atlasfabric_gateway/pools_http.py")

METHODS = ["_handle_put_pools", "_handle_validate_pools", "_engine_runtime_states",
           "_engine_ready", "_merged_model_view", "_handle_pool_models",
           "_pool_servable_view", "_handle_pools_servable_models",
           "_handle_pools_real_test", "_handle_v1_models", "_handle_pools_dry_run",
           "_handle_pools_status", "_passthrough_pump", "_pool_forward_once",
           "_handle_pool_inference"]
MODULE_DEFS = ["_pool_no_eligible_message", "_affected_pools_for_models"]
CLASSATTRS = ["_POOL_COOLDOWNS", "_POOL_ERROR_STATUS", "_POOL_RETRY_AFTER_S",
              "_POOL_ANTHROPIC_ERROR_TYPES", "_POOL_UPSTREAM_STATUS_TYPES"]
CONST_PREFIX = "POOL_"  # _POOL_* 模块级常量

REWRITES = {
    "root": "self.deps.root",
    "mgr": "self.deps.mgr",
    "_quota_store": "self.deps._quota_store",
    "_ADMIN_WRITE_LOCK": "self.deps._ADMIN_WRITE_LOCK",
    "_POOL_COOLDOWNS": "self.deps._POOL_COOLDOWNS",
}


def main():
    src = SRC.read_text()
    lines = src.splitlines(keepends=True)
    tree = ast.parse(src)

    top = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    segments = []
    for name in MODULE_DEFS:
        n = top[name]
        segments.append((n.lineno - 1, n.end_lineno - 1, "module", name))
    consts = [n for n in tree.body if isinstance(n, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id.startswith(CONST_PREFIX)
                      for t in n.targets)]
    const_names = [t.id for n in consts for t in n.targets
                   if isinstance(t, ast.Name)]
    for n in consts:
        segments.append((n.lineno - 1, n.end_lineno - 1, "module", "CONST"))
    classattrs = [n for n in tree.body if isinstance(n, ast.Assign)
                  and any(isinstance(t, ast.Name) and t.id in CLASSATTRS
                          for t in n.targets)]
    for n in classattrs:
        segments.append((n.lineno - 1, n.end_lineno - 1, "module", "CLASSATTR"))

    # _POOL_COOLDOWNS 修正：Module 级（:5694 顶层 Assign）——归 module 而非 CLASSATTR；
    # 若在顶层已捕获则跳过 CLASSATTR 重复
    handler = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)
                   and n.name == "Handler")
    moved_names = set()
    for s, e, k, n in segments:
        moved_names.add(n)
    for item in handler.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name in METHODS:
            start = item.lineno - 1
            while start > 0 and lines[start - 1].strip().startswith("@"):
                start -= 1
            segments.append((start, item.end_lineno - 1, "method", item.name))
            moved_names.add(item.name)
    segments.sort()

    out = []
    out.append('''"""模型池处理域（P0-3 G3 拆分——pools_http）。

内容=server.py C/B-E 块（_handle_put_pools.._handle_pool_inference 全族）+模块级
pools helper/常量/_POOL_COOLDOWNS 盒——**纯机械搬移**（T4_TRANSFORM 证据：
docs/sdd/2026-12-15-p03-server-split/t4_extract.py）；行为逐字同由
p03-split-parity.sh 钉。改写面仅注入前缀（injection-ledger.json）。
import 方向不变量：本模块**禁止** import server；跨域调用经 self.（mixin 共享）
或 from .cloud_handlers import（单向允许，如 _split_source_address）。
写者：线 B（vince-pc）——门禁清单 T6 收编。
"""
''')
    moved_module_src = "".join("".join(lines[s:e + 1]) for s, e, k, n in segments
                               if k == "module")
    free = free_names(moved_module_src)
    # 方法段自由名（改写后）补 import 判定
    moved_methods = []
    for s, e, k, n in segments:
        if k != "method":
            continue
        body = rewrite(textwrap.dedent("".join(lines[s:e + 1])))
        moved_methods.append(body)
    free |= free_names("".join(moved_methods))
    import_map = import_lines_for(free)
    out.extend(sorted(set(import_map)))
    out.append("\n\n")
    for s, e, k, n in segments:
        if k == "module":
            out.append("".join(lines[s:e + 1]))
            out.append("\n")
    out.append("\n\nclass PoolsHandlersMixin:\n")
    out.append('    """C/B-E 块池 Handler 方法（逐字搬移+注入前缀改写）。"""\n\n')
    for s, e, k, n in segments:
        if k == "method":
            body = rewrite(textwrap.dedent("".join(lines[s:e + 1])))
            out.append(textwrap.indent(body.rstrip("\n") + "\n", "    "))
            out.append("\n")
    DST.write_text("".join(out))

    # server.py：删段（倒序）、Handler 基类、符号回流 import
    for s, e, k, n in sorted(segments, reverse=True):
        del lines[s:e + 1]
    text = "".join(lines)
    text = text.replace("class Handler(CloudHandlersMixin, BaseHTTPRequestHandler):",
                        "class Handler(CloudHandlersMixin, PoolsHandlersMixin, BaseHTTPRequestHandler):", 1)
    names_to_import = sorted(set(MODULE_DEFS) | set(const_names) |
                             {n for n in CLASSATTRS})
    imp = ("from .pools_http import (  # P0-3 T4：池域搬移（mixin+符号回流）\n"
           "    PoolsHandlersMixin,\n"
           + "".join(f"    {n},\n" for n in names_to_import)
           + ")\n")
    anchor = "from .cloud_handlers import"
    idx = text.index(anchor)
    text = text[:idx] + imp + text[idx:]
    SRC.write_text(text)
    print(f"moved {len(segments)} segments; consts={const_names}; "
          f"cross-module refs needing self-deps handled")


def rewrite(chunk_text):
    import re
    for name, repl in REWRITES.items():
        chunk_text = re.sub(rf"(?<![\w.]){name}\b", repl, chunk_text)
    return chunk_text


def free_names(code):
    tree = ast.parse(code)
    bound = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            bound.add(n.id)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            bound.add(n.name)
            for a in list(n.args.args) + list(n.args.kwonlyargs):
                bound.add(a.arg)
            if n.args.vararg:
                bound.add(n.args.vararg.arg)
            if n.args.kwarg:
                bound.add(n.args.kwarg.arg)
        elif isinstance(n, ast.ClassDef):
            bound.add(n.name)
            for b in n.bases:
                if isinstance(b, ast.Name):
                    bound.add(b.id)
        elif isinstance(n, ast.arg):
            bound.add(n.arg)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                bound.add((a.asname or a.name).split(".")[0])
        elif isinstance(n, ast.ExceptHandler) and n.name:
            bound.add(n.name)
        elif isinstance(n, ast.comprehension):
            for t in ast.walk(n.target):
                if isinstance(t, ast.Name):
                    bound.add(t.id)
    free = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in bound:
            free.add(n.id)
    return free


def import_lines_for(free):
    stdlib = {"json", "re", "secrets", "time", "urllib", "threading", "socket",
              "fnmatch", "base64", "hashlib", "math"}
    relmap = {"cloud_mod": "cloud", "config": None, "oauth_mod": "oauth",
              "quota_mod": "quota", "translate_mod": "translate",
              "anthropic_reverse": "anthropic_reverse", "engine_mod": "engines",
              "pools_mod": "pools", "packs_mod": "packs", "cloud_handlers": None,
              "__version__": None}
    out = []
    for n in free:
        base = n.split(".")[0]
        if base in stdlib:
            out.append(f"import {base}\n")
        elif base in relmap and relmap[base]:
            out.append(f"from . import {relmap[base]} as {base}\n")
        elif base in ("config", "anthropic_reverse", "__version__"):
            out.append(f"from . import {base}\n")
    return out


if __name__ == "__main__":
    main()
