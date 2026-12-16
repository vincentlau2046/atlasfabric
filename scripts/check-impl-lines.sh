#!/usr/bin/env bash
# 分域实现线判定（docs/dual-machine-collaboration.md §1/§7 v2.1，P0-2=G2）。
# stdin = gh pr list --state open --json number,isDraft,files 的 JSON 数组；
# $1 = 当前 PR 号（正整数）。
# 实现 PR 一律按 diff 路径判定（packages/**、scripts/**），不按 PR 标题/自述。
# 豁免类：门禁基建（scripts/check-*.sh、scripts/acceptance/*gate*.sh、.github/**）
#         与 release 位（全部文件仅 package.json / CHANGELOG.md，根或 packages/** 下）
#         与测试面（packages/**/tests/**）——豁免先剥离，不参与域判定。
# 域判定：实现路径映射到 cloud（线 A）/routing（线 B）；未映射路径=core（共享文件/
#         未收编面）。PR 域=其实现路径域的并：恰为 {cloud} 或 {routing} 者为域内线；
#         含 core 或跨域并集 → general（全局线）。
# 冲突规则：general 与任何实现线冲突；同域（cloud∩cloud、routing∩routing）冲突；
#         cloud∩routing 不相交不冲突。当前 PR 存在编号更小的冲突实现 PR 时让位
#         （tie-break：小号胜，draft 计入）。
# exit 0 = 放行；exit 1 = 存在编号更小的冲突实现 PR；exit 2 = 输入非法。
set -euo pipefail

if [[ $# -ne 1 || ! ${1:-} =~ ^[0-9]+$ ]]; then
  printf 'Usage: check-impl-lines.sh <current-pr-number> < pr-list.json\n' >&2
  exit 2
fi

# 程序经 -c 传入，stdin 保留给 PR JSON（heredoc 会占用 stdin，不能用 python3 - <<）。
python3 -c '
import json
import sys

try:
    cur = int(sys.argv[1])
    prs = json.load(sys.stdin)
    if not isinstance(prs, list):
        raise ValueError("expected a JSON array")
except (ValueError, json.JSONDecodeError) as exc:
    print(f"invalid input: {exc}", file=sys.stderr)
    sys.exit(2)

RELEASE = ("package.json", "CHANGELOG.md")
# 域清单（与 docs/dual-machine-collaboration.md §7 v2.1 同源，改动须同 PR 同步两处）。
# 原则：默认 core（全局线），清单只收编双方预先约定、路径可稳定分域的面；
# 扩清单=改机制文档+本脚本（同 PR）。
CLOUD = {
    "packages/product/gateway/atlasfabric_gateway/cloud.py",
    "packages/product/gateway/atlasfabric_gateway/cloud_handlers.py",  # P0-3 T6 收编
    "packages/product/gateway/atlasfabric_gateway/importer.py",
    "packages/product/gateway/atlasfabric_gateway/oauth.py",
    "packages/product/gateway/atlasfabric_gateway/cloud_presets.json",
    "packages/console/src/workbenches/CloudWorkbench.tsx",
    "packages/console/src/workbenches/CloudWorkbench.test.tsx",
}
ROUTING = {
    "packages/product/gateway/atlasfabric_gateway/pools.py",
    "packages/product/gateway/atlasfabric_gateway/pools_http.py",  # P0-3 T6 收编
    "packages/console/src/workbenches/PoolsWorkbench.tsx",
    "packages/console/src/workbenches/PoolsWorkbench.test.tsx",
}


def path_domain(p):
    """实现路径 → "cloud" | "routing" | "core"（共享文件/未收编面）。"""
    if p in CLOUD:
        return "cloud"
    if p in ROUTING:
        return "routing"
    return "core"


def classify(pr):
    """→ "docs" | "release" | "impl:<domain>"，domain ∈ {cloud, routing, general}。"""
    paths = [f.get("path", "") for f in pr.get("files") or []]
    if not paths:
        return "docs"
    domains = set()
    impl = False
    for p in paths:
        base = p.rsplit("/", 1)[-1]
        if base in RELEASE:
            continue
        if p.startswith("packages/"):
            # 块13 #10（评审定见：豁免成立）：测试面不算实现线——tests/**
            # 修复类小 PR（如 fresh_port flake 修复）不再被实现线门禁阻塞；
            # 非测试路径照旧计 impl。
            if "/tests/" in p or p.endswith("/tests"):
                continue
            impl = True
            domains.add(path_domain(p))
        elif p.startswith("scripts/"):
            exempt = (p.startswith("scripts/check-") and base.endswith(".sh")) or (
                p.startswith("scripts/acceptance/") and "gate" in base and base.endswith(".sh")
            )
            if not exempt:
                impl = True
                domains.add(path_domain(p))
    if not impl:
        if all(p.rsplit("/", 1)[-1] in RELEASE for p in paths):
            return "release"
        return "docs"
    if domains == {"cloud"}:
        return "impl:cloud"
    if domains == {"routing"}:
        return "impl:routing"
    # 含 core（server.py/product-e2e.sh 等共享文件直到 P0-3/P0-4 拆分）或跨域
    # 并集 → 全局线。
    return "impl:general"


def pr_class(pr):
    return classify(pr)


def domain_of(cls):
    return cls.split(":", 1)[1] if cls.startswith("impl:") else None


def conflicts(a, b):
    """两实现域是否冲突：general 与任何线冲突；同域冲突；cloud∩routing 不冲突。"""
    if a == "general" or b == "general":
        return True
    return a == b


impl_prs = [
    (pr["number"], domain_of(pr_class(pr)))
    for pr in prs
    if isinstance(pr.get("number"), int) and pr_class(pr).startswith("impl:")
]
cur_cls = next((pr_class(pr) for pr in prs if pr.get("number") == cur), "docs")

if not cur_cls.startswith("impl:"):
    print(f"PR #{cur} is {cur_cls}; impl-line gate not applicable.")
    sys.exit(0)

cur_domain = domain_of(cur_cls)
blocking = sorted(n for n, d in impl_prs if n < cur and conflicts(cur_domain, d))
if blocking:
    print(
        f"PR #{cur} (impl:{cur_domain}) conflicts with open implementation "
        f"PR(s) {blocking} with smaller numbers (tie-break: smaller PR wins). "
        f"Domain rule (docs/dual-machine-collaboration.md §1 v2.1): one impl PR "
        f"per domain (cloud=线A, routing=线B); general/shared-file lines are "
        f"exclusive. Close this PR, wait for the earlier line to merge, or "
        f"rebase-only on shared files.",
        file=sys.stderr,
    )
    sys.exit(1)

peers = sorted(n for n, _ in impl_prs if n != cur)
print(
    f"PR #{cur} is the active implementation line "
    f"(impl:{cur_domain}; open impl PRs: {peers})."
)
sys.exit(0)
' "$1"
