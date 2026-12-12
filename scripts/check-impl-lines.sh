#!/usr/bin/env bash
# 单活跃实现线判定（docs/dual-machine-collaboration.md §1/§7）。
# stdin = gh pr list --state open --json number,isDraft,files 的 JSON 数组；
# $1 = 当前 PR 号（正整数）。
# 实现 PR 一律按 diff 路径判定（packages/**、scripts/**），不按 PR 标题/自述。
# 豁免类：门禁基建（scripts/check-*.sh、scripts/acceptance/*gate*.sh、.github/**）
#         与 release 位（全部文件仅 package.json / CHANGELOG.md，根或 packages/** 下）。
# exit 0 = 放行（当前为 docs/豁免 PR，或当前是编号最小的实现 PR）；
# exit 1 = 存在编号更小的其他 open 实现 PR（后开线让位，tie-break 小号胜）；
# exit 2 = 输入非法。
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


def classify(pr):
    paths = [f.get("path", "") for f in pr.get("files") or []]
    if not paths:
        return "docs"
    impl = []
    for p in paths:
        base = p.rsplit("/", 1)[-1]
        if base in RELEASE:
            continue
        if p.startswith("packages/"):
            # 块13 #10（评审定见：豁免成立）：测试面不算实现线——tests/**
            # 修复类小 PR（如 fresh_port flake 修复）不再被单实现线门禁阻塞；
            # 非测试路径照旧计 impl。
            if "/tests/" in p or p.endswith("/tests"):
                continue
            impl.append(p)
        elif p.startswith("scripts/"):
            exempt = (p.startswith("scripts/check-") and base.endswith(".sh")) or (
                p.startswith("scripts/acceptance/") and "gate" in base and base.endswith(".sh")
            )
            if not exempt:
                impl.append(p)
    if impl:
        return "impl"
    if all(p.rsplit("/", 1)[-1] in RELEASE for p in paths):
        return "release"
    return "docs"


impl_numbers = sorted(
    pr["number"] for pr in prs
    if isinstance(pr.get("number"), int) and classify(pr) == "impl"
)
cur_class = next((classify(pr) for pr in prs if pr.get("number") == cur), "docs")

if cur_class != "impl":
    print(f"PR #{cur} is {cur_class}; impl-line gate not applicable.")
    sys.exit(0)

smaller = [n for n in impl_numbers if n < cur]
if smaller:
    print(
        f"PR #{cur} is an implementation PR but open implementation PR(s) "
        f"{smaller} have smaller numbers (tie-break: smaller PR wins). "
        f"Single active implementation line: close this PR or wait for the "
        f"earlier line to merge (docs/dual-machine-collaboration.md §1).",
        file=sys.stderr,
    )
    sys.exit(1)

print(f"PR #{cur} is the active implementation line (open impl PRs: {impl_numbers}).")
sys.exit(0)
' "$1"
