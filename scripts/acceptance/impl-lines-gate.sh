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
# ── P0-2=G2 分域四自测案（docs/dual-machine-collaboration.md v2.1）──────────
# 域清单与协同文档 §7 同源：cloud=线 A（Mac 云端配置链）、routing=线 B（vince-pc 路由专项）、
# 其余=core（共享/未映射→全局线）。豁免类先剥离，不参与域判定。
CLOUD_A=$(pr 90 false "$(f packages/product/gateway/atlasfabric_gateway/cloud.py),$(f packages/console/src/workbenches/CloudWorkbench.tsx)")
CLOUD_A2=$(pr 92 false "$(f packages/product/gateway/atlasfabric_gateway/importer.py)")
ROUTE_B=$(pr 91 false "$(f packages/product/gateway/atlasfabric_gateway/pools.py),$(f packages/console/src/workbenches/PoolsWorkbench.tsx)")
ROUTE_B2=$(pr 93 false "$(f packages/product/gateway/atlasfabric_gateway/pools.py)")
CORE_G=$(pr 94 false "$(f packages/product/gateway/atlasfabric_gateway/server.py)")
# 自测案①：不相交双 PASS——cloud 线与 routing 线并存互不阻塞
expect_status 0 "分域①不相交双 PASS（cloud 在办，routing 放行）" "[$CLOUD_A,$ROUTE_B]" 91
expect_status 0 "分域①不相交双 PASS（routing 在办，cloud 放行）" "[$CLOUD_A,$ROUTE_B]" 90
# 自测案②：相交 fail——同域并列路径，小号胜；core（server.py 等共享/未映射）与任何实现线相交
expect_status 1 "分域②同域相交 fail（cloud 小号在办）" "[$CLOUD_A,$CLOUD_A2]" 92
expect_status 0 "分域②同域相交小号放行" "[$CLOUD_A,$CLOUD_A2]" 90
expect_status 1 "分域②core 共享路径与 cloud 相交（大号 core 让位）" "[$CLOUD_A,$CORE_G]" 94
expect_status 0 "分域②core 共享路径小号放行" "[$CLOUD_A,$CORE_G]" 90
expect_status 1 "分域②跨域混合 PR（cloud+routing 同 PR）按全局线让位" "[$CLOUD_A,$(pr 95 false "$(f packages/product/gateway/atlasfabric_gateway/cloud.py),$(f packages/product/gateway/atlasfabric_gateway/pools.py)")]" 95
# 自测案③：draft 计入——draft cloud PR 同样占域（号序 tie-break 不变：大号让位）
DRAFT_CLOUD=$(pr 96 true "$(f packages/product/gateway/atlasfabric_gateway/cloud.py)")
expect_status 1 "分域③draft cloud 计入（同域更大号让位）" "[$DRAFT_CLOUD,$(pr 98 false "$(f packages/product/gateway/atlasfabric_gateway/cloud.py)")]" 98
expect_status 0 "分域③draft cloud 不阻塞 routing（不相交）" "[$DRAFT_CLOUD,$ROUTE_B]" 91
# 自测案④：豁免保持——release/tests/门禁基建在分域下照旧豁免
expect_status 0 "分域④release 位豁免保持" "[$CLOUD_A,$ROUTE_B,$RELEASE68]" 68
expect_status 0 "分域④tests/** 豁免保持" "[$CLOUD_A,$ROUTE_B,$TESTS80]" 80
expect_status 0 "分域④门禁基建豁免保持" "[$CLOUD_A,$ROUTE_B,$INFRA60]" 60
# P0-3 T6 收编钉：新模块按域归类
CLOUD_CH=$(pr 100 false "$(f packages/product/gateway/atlasfabric_gateway/cloud_handlers.py)")
ROUTE_PH=$(pr 101 false "$(f packages/product/gateway/atlasfabric_gateway/pools_http.py)")
expect_status 0 "T6 收编：cloud_handlers=cloud 域，与 routing 并行放行" "[$CLOUD_CH,$ROUTE_B]" 100
expect_status 0 "T6 收编：pools_http=routing 域，与 cloud 并行放行" "[$CLOUD_A,$ROUTE_PH]" 101
expect_status 1 "T6 收编：同域大号仍让位（cloud_handlers 对 cloud.py）" "[$CLOUD_A,$CLOUD_CH]" 100
# 旧规则回归：双 general 全局线仍小号胜
expect_status 0 "分域回归：双 core 全局线小号胜（旧例语义保持）" "[$CORE_G,$(pr 97 false "$(f packages/product/gateway/atlasfabric_gateway/connect.py)")]" 94
expect_status 0 "空列表，当前非实现" "[]" 99
expect_status 2 "非法 JSON" "not-json" 70
expect_status 2 "非法 PR 号参数" "[$IMPL70]" "abc"

if [ "$failures" -gt 0 ]; then
  printf 'IMPL-LINES-GATE FAIL (%s)\n' "$failures" >&2
  exit 1
fi
echo "IMPL-LINES-GATE PASS"
