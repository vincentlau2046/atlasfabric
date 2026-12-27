#!/usr/bin/env bash
# 0.1.69 Hint 首期（方案 §4 步3）：hint-report.sh 报告投影自测——合成 Git
# 历史，无网络无实例（mainline-gate.sh 同型）。
#   A05 断言独立：断言退出码在报告器正常/关闭/故障三态下原样透传；
#   A07 定位纪律：唯一 hunk → file:line；多处/删行/域外/无 diff → 摘要。
set -euo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
reporter="$repo/scripts/hint-report.sh"
fixture=$(mktemp -d "${TMPDIR:-${RUNNER_TEMP:-/tmp}}/af-hint-report.XXXXXXXX")
trap 'rm -rf -- "$fixture"' EXIT

unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR
cd "$fixture"
git init -q --initial-branch=main --template=
git config --local user.name 'Gate Test'
git config --local user.email 'gate-test@example.invalid'
git config --local commit.gpgsign false
git config --local core.hooksPath "$fixture/no-hooks"

DOMAIN=packages/product/gateway/atlasfabric_gateway/pools.py

# base 预置域文件（3 行）——删行场景由此可表达纯删除 hunk
mkdir -p "$(dirname "$DOMAIN")"
printf 'line-1\nline-2\nline-3\n' > "$DOMAIN"
git add "$DOMAIN"
git commit -qm base --allow-empty
git update-ref refs/remotes/origin/main HEAD
base_sha=$(git rev-parse refs/remotes/origin/main)

failures=0
expect_status() {
  local want=$1 label=$2 rc=0 output
  shift 2
  output=$(bash "$reporter" "$@" 2>&1) || rc=$?
  if [ "$rc" -eq "$want" ]; then
    printf 'PASS: %s\n' "$label"
  else
    printf 'FAIL: %s (expected exit %s, got %s)\n%s\n' "$label" "$want" "$rc" "$output" >&2
    failures=$((failures + 1))
  fi
}
expect_report() {
  local label=$1 pattern=$2 rc=0 output
  shift 2
  output=$(bash "$reporter" "$@" 2>&1) || rc=$?
  if printf '%s\n' "$output" | grep -qE "$pattern"; then
    printf 'PASS: %s\n' "$label"
  else
    printf 'FAIL: %s (pattern not found; reporter exit %s)\n%s\n' "$label" "$rc" "$output" >&2
    failures=$((failures + 1))
  fi
}

# ── 场景一：单 hunk + 域外改动并存（A07 域过滤 + 行注释） ──
git switch -qc scen-single
printf 'line-1x\nline-2\nline-3\n' > "$DOMAIN"
printf 'changed\n' > outside.txt
git add -A && git commit -qm 'single domain hunk + outside change'

# ── A05：断言退出码透传（报告器三态） ──
expect_status 0 'A05: passing assertion exits 0 with report on' -- true
expect_status 7 'A05: failing assertion keeps its own exit code' -- sh -c 'exit 7'
rc=0; output=$(AF_HINT_REPORT=off bash "$reporter" -- sh -c 'exit 7' 2>&1) || rc=$?
if [ "$rc" -eq 7 ] && [ -z "$output" ]; then
  printf 'PASS: A05: report off = silent assertion passthrough\n'
else
  printf 'FAIL: A05: report off (expected exit 7 + no output, got rc=%s out=%s)\n' "$rc" "$output" >&2
  failures=$((failures + 1))
fi

# 报告器故障（base 引用缺失 → 定位机制不可用）——断言退出码仍原样
git update-ref -d refs/remotes/origin/main
rc=0; output=$(bash "$reporter" -- sh -c 'exit 7' 2>&1) || rc=$?
if [ "$rc" -eq 7 ] && printf '%s\n' "$output" | grep -q 'hint-report-fault'; then
  printf 'PASS: A05: reporter fault demoted to summary, exit preserved\n'
else
  printf 'FAIL: A05: reporter fault (expected exit 7 + fault marker, got rc=%s)\n%s\n' "$rc" "$output" >&2
  failures=$((failures + 1))
fi
git update-ref refs/remotes/origin/main "$base_sha"

# ── A07：定位纪律 ──
expect_report 'A07: single domain hunk annotates file:line (outside excluded)' \
  "^location=$DOMAIN:[0-9]+\$" -- true

git switch -qc scen-two main
printf 'line-1x\nline-2\nline-3x\n' > "$DOMAIN"
git commit -qam 'two domain hunks'
expect_report 'A07: multiple hunks fall back to summary' \
  '^location=summary:multiple$' -- true

git switch -qc scen-delete scen-single
git rm -q "$DOMAIN" && git commit -qm 'delete domain file'
expect_report 'A07: deleted domain file anchors nothing → summary' \
  '^location=summary:' -- true

# ── 报告内容契约：规则标识、完整 SHA、断言入口逐字、预期/实测 ──
git switch -q scen-single
expect_report 'report carries rule id' \
  '^rule_id=routing.local_not_ready$' -- true
expect_report 'report carries full head sha' \
  '^head=[0-9a-f]{40}$' -- true
expect_report 'report carries full base sha' \
  "^base=$base_sha\$" -- true
expect_report 'report records the assertion entry verbatim' \
  '^assertion=synthetic-assertion --flag$' -- synthetic-assertion --flag
expect_report 'report carries expected/actual pair' \
  '^expected=' -- true
expect_report 'passing assertion reports 符合' \
  '^actual=符合' -- true
expect_report 'failing assertion reports 偏离' \
  '^actual=偏离' -- sh -c 'exit 7'

[ "$failures" -eq 0 ]
printf 'AF-HINT-REPORT-E2E PASS\n'
