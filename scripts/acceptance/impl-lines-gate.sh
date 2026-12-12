#!/usr/bin/env bash
# 合成自测：真实 check-impl-lines.sh 对合成 PR JSON 列表。无网络、无产品实例。
# 惯例对齐 scripts/acceptance/mainline-gate.sh（PR #60）。
set -euo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
gate="$repo/scripts/check-impl-lines.sh"

failures=0
expect_status() {
  local want=$1 label=$2 json=$3 cur=$4 rc=0 output
  output=$(printf '%s' "$json" | bash "$gate" "$cur" 2>&1) || rc=$?
  if [ "$rc" -eq "$want" ]; then
    printf 'PASS: %s\n' "$label"
  else
    printf 'FAIL: %s (want exit %s, got %s)\n%s\n' "$label" "$want" "$rc" "$output"
    failures=$((failures + 1))
  fi
}

pr() { printf '{"number":%s,"isDraft":%s,"files":[%s]}' "$1" "$2" "$3"; }
f() { printf '{"path":"%s"}' "$1"; }

DOCS10=$(pr 10 false "$(f docs/a.md),$(f CLAUDE.md)")
IMPL65=$(pr 65 false "$(f packages/product/gateway/x.py)")
IMPL70=$(pr 70 false "$(f packages/product/gateway/y.py)")
DRAFT65=$(pr 65 true "$(f packages/product/gateway/x.py)")
RELEASE66=$(pr 66 false "$(f package.json),$(f CHANGELOG.md)")
# 真实 bump 位形状：0.1.8 版本位提交 5262e4f 实测三文件
RELEASE68=$(pr 68 false "$(f CHANGELOG.md),$(f packages/product/package.json),$(f packages/product/CHANGELOG.md)")
INFRA60=$(pr 60 false "$(f .github/workflows/mainline.yml),$(f CLAUDE.md),$(f scripts/check-mainline.sh),$(f scripts/acceptance/mainline-gate.sh)")
SNEAK65=$(pr 65 false "$(f docs/plan.md),$(f scripts/acceptance/product-e2e.sh)")
MIXED65=$(pr 65 false "$(f scripts/check-foo.sh),$(f packages/product/gateway/z.py)")

expect_status 0 "仅 docs PR，当前为 docs" "[$DOCS10]" 10
expect_status 0 "唯一实现线，当前即该线" "[$IMPL65]" 65
expect_status 1 "后开实现线让位（小号 65 在办）" "[$IMPL65,$IMPL70]" 70
expect_status 0 "先开实现线放行（大号 70 在办）" "[$IMPL65,$IMPL70]" 65
expect_status 0 "docs PR 不被双实现线拦" "[$IMPL65,$IMPL70,$DOCS10]" 10
expect_status 0 "release 位 PR 豁免（根 bump 位）" "[$IMPL70,$RELEASE66]" 70
expect_status 0 "release 位 PR 豁免（真实 bump 位含 packages/product）" "[$IMPL70,$RELEASE68]" 70
expect_status 0 "release PR 自身不被更早实现线拦" "[$IMPL65,$RELEASE68]" 68
expect_status 0 "门禁基建 PR 豁免" "[$IMPL70,$INFRA60]" 70
expect_status 1 "draft 实现 PR 计入" "[$DRAFT65,$IMPL70]" 70
expect_status 1 "docs 标题夹带 scripts 实现按路径计入" "[$SNEAK65,$IMPL70]" 70
expect_status 1 "豁免路径+实现路径混合仍计入" "[$MIXED65,$IMPL70]" 70
# 块13 #10：tests/** 豁免（测试面修复不算实现线）；混合 tests+实现仍计 impl
TESTS80=$(pr 80 false "$(f packages/product/gateway/tests/_harness.py),$(f packages/product/gateway/tests/test_x.py)")
expect_status 0 "tests/** 豁免（纯测试面修复 PR）" "[$IMPL70,$TESTS80]" 80
MIXEDTESTS81=$(pr 81 false "$(f packages/product/gateway/tests/_harness.py),$(f packages/product/gateway/server.py)")
expect_status 1 "tests 豁免不外溢（tests+实现混合仍计 impl）" "[$IMPL70,$MIXEDTESTS81]" 81
expect_status 0 "tests 豁免不反向卡既有实现线" "[$TESTS80,$IMPL70]" 70
expect_status 0 "空列表，当前非实现" "[]" 99
expect_status 2 "非法 JSON" "not-json" 70
expect_status 2 "非法 PR 号参数" "[$IMPL70]" "abc"

if [ "$failures" -gt 0 ]; then
  printf 'IMPL-LINES-GATE FAIL (%s)\n' "$failures" >&2
  exit 1
fi
echo "IMPL-LINES-GATE PASS"
