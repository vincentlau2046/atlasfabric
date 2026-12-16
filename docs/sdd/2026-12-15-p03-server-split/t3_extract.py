#!/usr/bin/env python3
"""P0-3 T3 一次性抽取变换：server.py → cloud_handlers.py（证据脚本，跑一次入档）。

按 AST 定界搬移（行号漂移免疫）：
- 模块级：CLOUD_* 常量块（:92-113 区）、_cloud_probe_model、_split_source_address、
  _cloud_provider_model、_anthropic_messages_path、_openai_chat_path、_CloudHttpError
- Handler 方法：A 块全部（_cloud_body.._handle_cloud_provider_alias）+
  _resolve_direct_target
- 改写（injection-ledger）：root/_oauth_ledger/_quota_store→self.deps.X；
  _cloud_candidates/_cloud_last_discovery→self.cloud_rt.X；
  _generation_meta_locked→self.deps._generation_meta_locked；
  _ADMIN_WRITE_LOCK→self.deps._ADMIN_WRITE_LOCK（deps 接线在 server.py 加）
- server.py：删搬移段、Handler 改基类、补 from .cloud_handlers import …
"""
import ast
import re
import sys
from pathlib import Path

SRC = Path("packages/product/gateway/atlasfabric_gateway/server.py")
DST = Path("packages/product/gateway/atlasfabric_gateway/cloud_handlers.py")

MODULE_DEFS = ["_cloud_probe_model", "_split_source_address", "_cloud_provider_model",
               "_anthropic_messages_path", "_openai_chat_path", "_CloudHttpError"]
MODULE_CONSTS = ["CLOUD_MODELS_URL_SUFFIX", "CLOUD_DEFAULT_TIMEOUT_S",
                 "CLOUD_DISCOVER_TIMEOUT_S", "CLOUD_PROBE_TIMEOUT_CAP_S",
                 "CLOUD_RETRY_WINDOW_S", "CLOUD_BACKOFF_BASE_S", "CLOUD_BACKOFF_CAP_S",
                 "CLOUD_TOKEN_BUCKET", "CLOUD_PRESets"]  # 实际名单以 AST 定位为准
METHODS = ["_cloud_body", "_cloud_mutate", "_cloud_view", "_cloud_key",
           "_cloud_oauth_pick", "_cloud_credential", "_set_auth_header",
           "_handle_oauth_login", "_handle_oauth_login_status", "_handle_oauth_delete",
           "_cloud_parse", "_handle_cloud_add", "_handle_cloud_delete",
           "_handle_cloud_discover", "_handle_cloud_test", "_handle_cloud_provider_test",
           "_handle_cloud_provider_models", "_handle_cloud_provider_update",
           "_handle_cloud_provider_alias", "_resolve_direct_target"]
CONST_PREFIX = "CLOUD_"
CONST_EXCLUDE = {"CLOUD_MODELS_URL"}  # 以实际 AST 扫描为准

REWRITES = {
    "root": "self.deps.root",
    "log": "self.deps.log",
    "_oauth_ledger": "self.deps._oauth_ledger",
    "_quota_store": "self.deps._quota_store",
    "_cloud_candidates": "self.cloud_rt._cloud_candidates",
    "_cloud_last_discovery": "self.cloud_rt._cloud_last_discovery",
    "_generation_meta_locked": "self.deps._generation_meta_locked",
    "_ADMIN_WRITE_LOCK": "self.deps._ADMIN_WRITE_LOCK",
}


def main():
    import textwrap
    src = SRC.read_text()
    lines = src.splitlines(keepends=True)
    tree = ast.parse(src)

    # ---- 模块级符号定位（顶层）----
    top = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    consts = [n for n in tree.body if isinstance(n, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id.startswith(CONST_PREFIX)
                      for t in n.targets)]
    const_names = [t.id for n in consts for t in n.targets
                   if isinstance(t, ast.Name) and t.id.startswith(CONST_PREFIX)]

    segments = []  # (start_line0, end_line0_inclusive, kind, name)
    for name in MODULE_DEFS:
        n = top[name]
        segments.append((n.lineno - 1, n.end_lineno - 1, "module", name))
    for n in consts:
        segments.append((n.lineno - 1, n.end_lineno - 1, "module", "CONST"))

    handler = next(n for n in ast.walk(ms_tree(tree)) if isinstance(n, ast.ClassDef)
                   and n.name == "Handler")
    for item in handler.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name in METHODS:
            start = item.lineno - 1
            # 吞装饰器行（AST lineno 不含 @ 行——R3 教训：@staticmethod 切断）
            while start > 0 and lines[start - 1].strip().startswith("@"):
                start -= 1
            segments.append((start, item.end_lineno - 1, "method", item.name))
    # Handler 类属性随域搬移（_SPEC_ATTRS：仅 _handle_cloud_provider_models 消费）
    for item in handler.body:
        if isinstance(item, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "_SPEC_ATTRS" for t in item.targets):
            segments.append((item.lineno - 1, item.end_lineno - 1, "classattr",
                             "_SPEC_ATTRS"))
    segments.sort()
    covered = set()
    for s, e, _, _ in segments:
        for i in range(s, e + 1):
            covered.add(i)
    # 连续段合并（保注释群：向前吞紧邻注释/装饰器行由 AST lineno 已含装饰器，
    # 前置独立注释不吞——搬移以符号为块，散注释留原地）

    moved_lines = []
    moved_methods = []
    for s, e, kind, name in segments:
        chunk = lines[s:e + 1]
        moved_lines.append((s, e, kind, name, chunk))

    # ---- 改写：仅 method 段做裸名前缀化 ----
    def rewrite(chunk_text):
        for name, repl in REWRITES.items():
            chunk_text = re.sub(rf"(?<![\w.]){name}\b", repl, chunk_text)
        # self. 前缀的 root/log 等不该被改——REWRITES 用 (?<![\w.]) 已挡 self.root
        return chunk_text

    # ---- 生成 cloud_handlers.py ----
    out = []
    out.append('''"""云端 provider/OAuth 处理域（P0-3 G3 拆分——cloud_handlers）。

内容=server.py A 块（_cloud_body.._handle_cloud_provider_alias）+模块级 cloud
helper/常量+_CloudHttpError+_resolve_direct_target+_cloud_probe_model——**纯机械
搬移**（T3_TRANSFORM 证据：docs/sdd/2026-12-15-p03-server-split/t3_extract.py）；
行为逐字同由 p03-split-parity.sh 钉。改写面仅注入前缀（injection-ledger.json）：
闭包局部态 → self.deps.X / self.cloud_rt.X。import 方向不变量：本模块**禁止**
import server（pools_http→本模块单向允许）；跨域调用经 self. 或既有 cloud_mod。
写者：线 A（Mac）——门禁清单 T6 收编。
"""
''')
    # imports：搬移段自由名分析
    moved_src = "".join("".join(c) for *_, c in moved_lines)
    moved_methods_src = "".join("".join(c) for s, e, k, n, c in moved_lines if k == "method")
    moved_methods_src = rewrite(moved_methods_src)
    free = free_names(moved_src)
    import_map = import_lines_for(free, src)
    out.extend(import_map)
    out.append("\n\n")
    # 模块级段原样
    for s, e, kind, name, chunk in moved_lines:
        if kind == "module":
            out.append("".join(chunk))
            out.append("\n")
    out.append("\n\nclass CloudHandlersMixin:\n")
    out.append('    """A 块云端/OAuth Handler 方法（逐字搬移+注入前缀改写）。"""\n\n')
    for s2, e2, kind2, name2, chunk2 in moved_lines:
        if kind2 == "classattr":
            body = textwrap.dedent("".join(chunk2)).rstrip("\n")
            out.append(textwrap.indent(body + "\n", "    "))
            out.append("\n")
    import textwrap
    for s2, e2, kind2, name2, chunk2 in moved_lines:
        if kind2 != "method":
            continue
        body = rewrite(textwrap.dedent("".join(chunk2)))
        out.append(textwrap.indent(body.rstrip("\n") + "\n", "    "))
        out.append("\n")
    DST.write_text("".join(out))

    # ---- server.py：删段（倒序）、补 import、Handler 基类、deps._ADMIN_WRITE_LOCK ----
    for s, e, kind, name, chunk in sorted(moved_lines, reverse=True):
        del lines[s:e + 1]
    text = "".join(lines)
    text = text.replace("class Handler:", "class Handler(CloudHandlersMixin):", 1)
    # import 块插入（from .cloud_handlers import ...）
    imp = ("from .cloud_handlers import (  # P0-3 T3：云端域搬移（mixin+符号回流）\n"
           "    CloudHandlersMixin,\n"
           + "".join(f"    {n},\n" for n in sorted(set(MODULE_DEFS) | set(const_names)))
           + ")\n")
    anchor = re.search(r"^from \. import cloud as cloud_mod$", text, re.M)
    if anchor:
        text = text[:anchor.start()] + imp + text[anchor.start():]
    else:
        m = re.search(r"^from \.", text, re.M)
        text = text[:m.start()] + imp + text[m.start():]
    # deps 接线补 _ADMIN_WRITE_LOCK
    text = text.replace("_domain_revision=_domain_revision, _gpu_capability=_gpu_capability)",
                        "_domain_revision=_domain_revision, _gpu_capability=_gpu_capability,\n"
                        "        _ADMIN_WRITE_LOCK=_ADMIN_WRITE_LOCK)")
    SRC.write_text(text)
    print(f"moved {len(moved_lines)} segments; consts={const_names}")


def ms_tree(tree):
    return tree


def free_names(code):
    """搬移代码的自由名（Load 且非局部绑定、非 self.attr）——定 import 需求。"""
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


def import_lines_for(free, src):
    """从 server.py 既有 import 表映射搬移段所需 import 行。"""
    src_tree = ast.parse(src)
    stdlib_mods = {"json", "re", "secrets", "time", "urllib", "threading",
                   "http", "os", "sys", "base64", "hashlib", "socket", "email"}
    out = []
    rel = sorted(n for n in free if n.startswith("cloud_mod") or
                 n.split(".")[0] in {"cloud", "config", "oauth", "quota", "translate",
                                     "translate_mod", "cloud_presets", "anthropic_reverse",
                                     "engine_mod", "pools", "packs", "health", "observability",
                                     "proxy", "requestlog", "device", "locking", "upgrade",
                                     "connect", "deploy_wizard"})
    for n in free:
        base = n.split(".")[0]
        if base in stdlib_mods:
            out.append(f"import {base}\n")
        elif base in {"cloud_mod", "config", "oauth_mod", "quota_mod", "translate_mod",
                      "anthropic_reverse", "engine_mod", "pools_mod", "packs_mod"}:
            out.append(f"from . import {base[:-4] if base.endswith('_mod') else base}\n")
    return sorted(set(out))


if __name__ == "__main__":
    main()
