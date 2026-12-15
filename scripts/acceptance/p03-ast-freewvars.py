#!/usr/bin/env python3
"""P0-3 T2 AST 静态完备性检查（plan PS-1）：提取 make_server 闭包自由变量集，
对照注入改写清单销账——把「漏改=NameError 即红」升级为机械性证明。

原理：make_server 内嵌 Handler 类的方法通过闭包引用 make_server 局部名；
拆分后这些名字必须是 self._deps.X / self._cloud_rt.X 的显式注入。本脚本：
1. 收集 make_server 直属 body 绑定的局部名（不下钻嵌套 def/class 作用域）；
2. 对 Handler 每个方法收集引用这些名的 Name(Load) 节点——即闭包引用面；
3. 对照销账清单（--ledger，JSON：name → disposition），报告未销账/多销账；
4. 拆分完成后对拆分树重跑 = 零闭包引用（销账全绿）。

用法：
  p03-ast-freewvars.py <server.py>                    # 只出引用面清单（stdout）
  p03-ast-freewvars.py <server.py> --ledger <json>    # 销账核对（exit=未销账数）
"""
import ast
import json
import sys
from collections import defaultdict

SCOPE_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def make_server_locals(fn):
    """make_server 直属 body 绑定的名字（参数+赋值+导入+def/class+控制流目标）。"""
    locals_ = set(a.arg for a in fn.args.args + fn.args.kwonlyargs)
    if fn.args.vararg:
        locals_.add(fn.args.vararg.arg)
    if fn.args.kwarg:
        locals_.add(fn.args.kwarg.arg)

    def bind(node):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            locals_.add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                locals_.add((a.asname or a.name).split(".")[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            locals_.add(node.name)  # def/class 名绑定本层，但不进其 body
            return
        elif isinstance(node, ast.ExceptHandler) and node.name:
            locals_.add(node.name)
        for child in ast.iter_child_nodes(node):
            if isinstance(node, SCOPE_NODES):
                continue  # 嵌套作用域不贡献 make_server 局部
            bind(child)

    for stmt in fn.body:
        bind(stmt)
    return locals_


def main():
    path = sys.argv[1]
    tree = ast.parse(open(path).read())
    ms = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
              and n.name == "make_server")
    locals_ = make_server_locals(ms)

    handler = next(n for n in ast.walk(ms) if isinstance(n, ast.ClassDef)
                   and n.name == "Handler")
    refs = defaultdict(lambda: defaultdict(int))  # name -> method -> count
    for method in handler.body:
        if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        method_locals = {a.arg for a in method.args.args}
        bound = set(method_locals)
        for node in ast.walk(method):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                bound.add(node.id)
        for node in ast.walk(method):
            if (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
                    and node.id in locals_ and node.id not in bound):
                refs[node.id][method.name] += 1

    if len(sys.argv) < 4 or sys.argv[2] != "--ledger":
        print(f"# make_server 闭包引用面（{sum(sum(m.values()) for m in refs.values())} refs, "
              f"{len(refs)} names）")
        for name in sorted(refs, key=lambda n: -sum(refs[n].values())):
            total = sum(refs[name].values())
            ms_list = ", ".join(f"{m}:{c}" for m, c in
                                sorted(refs[name].items(), key=lambda x: -x[1]))
            print(f"{name}\t{total}\t{ms_list}")
        return

    ledger = json.load(open(sys.argv[3]))
    ledger = {k: v for k, v in ledger.items() if not k.startswith("_")}
    unmapped = {n: dict(refs[n]) for n in refs if n not in ledger}
    stale = [n for n in ledger if n not in refs]
    print(f"引用面 {len(refs)} names；销账清单 {len(ledger)} 项")
    if unmapped:
        print(f"UNMAPPED（引用面有、清单无）: {len(unmapped)}")
        for n in sorted(unmapped):
            print(f"  {n}: {unmapped[n]}")
    if stale:
        print(f"STALE（清单有、引用面无=已清零，可从清单删除）: {stale}")
    sys.exit(1 if unmapped else 0)


if __name__ == "__main__":
    main()
