#!/usr/bin/env bash
# Test the real CLI against local Git history. No network or product instance.
set -euo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
gate="$repo/scripts/check-mainline.sh"
fixture=$(mktemp -d "${TMPDIR:-${RUNNER_TEMP:-/tmp}}/af-mainline.XXXXXXXX")
trap 'rm -rf -- "$fixture"' EXIT

unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR
cd "$fixture"
git init -q --initial-branch=main --template=
git config --local user.name 'Gate Test'
git config --local user.email 'gate-test@example.invalid'
git config --local commit.gpgsign false
git config --local core.hooksPath "$fixture/no-hooks"
git commit -qm base --allow-empty
git update-ref refs/remotes/origin/main HEAD
git switch -qc topic
git commit -qm feature --allow-empty
pr_head=$(git rev-parse HEAD)

failures=0
expect_status() {
  local want=$1 label=$2 rc=0 output
  shift 2
  output=$(bash "$gate" "$@" 2>&1) || rc=$?
  if [ "$rc" -eq "$want" ]; then
    printf 'PASS: %s\n' "$label"
  else
    printf 'FAIL: %s (expected exit %s, got %s)\n%s\n' "$label" "$want" "$rc" "$output" >&2
    failures=$((failures + 1))
  fi
}

expect_status 0 'PR head contains current main' "$pr_head"

git switch -q main
git commit -qm 'main advances' --allow-empty
git update-ref refs/remotes/origin/main HEAD
expect_status 1 'PR that was current becomes stale after main advances' "$pr_head"

# Reproduce the runner's merge ref: its checkout HEAD contains current main,
# while the PR head does not. Testing HEAD here would incorrectly pass.
git switch -qc ci-merge
git merge -q --no-edit --no-ff "$pr_head"
expect_status 1 'synthetic merge checkout does not make the actual PR head current' "$pr_head"

git switch -q topic
git merge -q --no-edit --no-ff refs/remotes/origin/main
updated_head=$(git rev-parse HEAD)
expect_status 0 'updating the topic branch with main restores eligibility' "$updated_head"

expect_status 2 'non-SHA PR head fails closed' main
expect_status 2 'missing PR commit fails closed' 0000000000000000000000000000000000000001
git update-ref -d refs/remotes/origin/main
expect_status 2 'missing origin/main fails closed' "$updated_head"

[ "$failures" -eq 0 ]
printf 'AF-MAINLINE-E2E PASS\n'
