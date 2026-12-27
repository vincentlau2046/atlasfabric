#!/usr/bin/env bash
# 0.1.69 Hint 首期（方案 docs/sdd/architecture-hints/plan.md §2「PR 报告与断言」
# / §4 步3）：规则证据的 PR 报告投影——同规则标识（routing.local_not_ready），
# 证据为断言实际读取的输出。
#
# 断言独立（A05）：本脚本退出码 = 断言命令的退出码，报告器自身故障绝不改写；
# AF_HINT_REPORT=off 时静默直通（无任何报告输出）。
# 定位纪律（A07）：证据可对应到当前 diff 中**唯一** hunk（且含新增行）才标
# file:line；多处（summary:multiple）、纯删行（summary:deleted）、域外/无 diff
# （summary:no_domain_diff）、git 证据不可用（summary:unresolved）一律摘要。
# 自测：scripts/acceptance/hint-report-gate.sh（合成历史，无网络无实例）。
#
# 用法：hint-report.sh [--head <40位SHA>] -- <断言命令...>
#   --head   PR 实际 head（CI 的 pull_request checkout 是合成合并提交，须显式
#            传入事件 head SHA——mainline.yml 同款纪律）；缺省=当前 HEAD。
set -uo pipefail

DOMAIN_FILES=(
  packages/product/gateway/atlasfabric_gateway/pools.py
  packages/product/gateway/atlasfabric_gateway/pools_http.py
)
RULE_ID=routing.local_not_ready
EXPECTED_TEXT="本地未就绪候选按规则排除（reason=local_not_ready，included=false）"
IMPACT_TEXT="候选纳入结果偏离规则预期时，本报告提供来源与定位；不改变断言退出码"
NEXT_STEP_TEXT="核对选择器判定与本次 diff 证据；处理动作由评审与维护者触发"

head_arg=""
while [ $# -gt 0 ]; do
  case "$1" in
    --head) head_arg="${2:-}"; shift 2 ;;
    --) shift; break ;;
    *) printf 'hint-report: unexpected argument %s\n' "$1" >&2; exit 2 ;;
  esac
done
if [ $# -eq 0 ]; then
  printf 'hint-report: expected assertion command after --\n' >&2
  exit 2
fi

# ── 断言先行：退出码与输出是本报告的证据源（独立于报告器后续一切故障） ──
assertion="$*"
assert_out=$("$@" 2>&1)
assertion_rc=$?

report_off=${AF_HINT_REPORT:-}
if [ "$report_off" = "off" ]; then
  exit "$assertion_rc"
fi

fault=""
head_sha=""
base_sha=""

resolve_head() {
  if [ -n "$head_arg" ]; then
    git rev-parse --verify "${head_arg}^{commit}" 2>/dev/null
  else
    git rev-parse HEAD 2>/dev/null
  fi
}

if head_sha=$(resolve_head); then
  : # head 可解析
else
  head_sha=""
  fault="head unresolved"
fi
if [ -n "$head_sha" ] \
    && base_sha=$(git rev-parse --verify 'refs/remotes/origin/main^{commit}' 2>/dev/null); then
  : # base 可解析
else
  base_sha=""
  fault="${fault:+$fault; }base unresolved"
fi

location="summary:unresolved"
if [ -n "$head_sha" ] && [ -n "$base_sha" ] \
    && top=$(git rev-parse --show-toplevel 2>/dev/null); then
  domain_args=()
  for f in "${DOMAIN_FILES[@]}"; do domain_args+=("$f"); done
  if diff_out=$(cd "$top" && git diff -U0 --no-color "$base_sha" "$head_sha" \
      -- "${domain_args[@]}" 2>/dev/null); then
    # hunk 解析：文件、新起点、是否含新增行（awk 逐段状态机）
    parsed=$(printf '%s\n' "$diff_out" | awk '
      BEGIN { hunks = 0 }
      /^\+\+\+ / { curfile = substr($2, 3); next }
      /^@@ / {
        hunks++
        match($0, /\+[0-9]+/)
        start[hunks] = substr($0, RSTART+1, RLENGTH-1) + 0
        file[hunks] = curfile
        added[hunks] = 0
        next
      }
      /^\+/ { added[hunks]++ }
      END {
        printf "%d\n", hunks
        for (i = 1; i <= hunks; i++) printf "%s %d %d\n", file[i], start[i], added[i]
      }')
    hunk_count=$(printf '%s\n' "$parsed" | head -n 1)
    case "$hunk_count" in
      0) location="summary:no_domain_diff" ;;
      1)
        first=$(printf '%s\n' "$parsed" | sed -n '2p')
        f=${first%% *}; rest=${first#* }; s=${rest%% *}; a=${rest#* }
        if [ "${a:-0}" -gt 0 ]; then
          location="$f:$s"
        else
          location="summary:deleted"
        fi
        ;;
      *) location="summary:multiple" ;;
    esac
  else
    fault="${fault:+$fault; }git diff failed"
  fi
fi

# ── 报告面（stdout；故障面 stderr 单独可见——方案「报告故障单独可见」） ──
if [ -n "$fault" ]; then
  printf 'hint-report-fault: %s; location demoted to summary\n' "$fault" >&2
fi
printf 'hint-report: rule evidence projection (0.1.69)\n'
printf 'rule_id=%s\n' "$RULE_ID"
[ -n "$head_sha" ] && printf 'head=%s\n' "$head_sha"
[ -n "$base_sha" ] && printf 'base=%s\n' "$base_sha"
printf 'assertion=%s\n' "$assertion"
printf 'expected=%s\n' "$EXPECTED_TEXT"
if [ "$assertion_rc" -eq 0 ]; then
  printf 'actual=符合（退出码 %s）\n' "$assertion_rc"
else
  printf 'actual=偏离（退出码 %s）\n' "$assertion_rc"
fi
if [ -n "$assert_out" ]; then
  printf '%s\n' "$assert_out" | tail -n 5 | sed 's/^/evidence: /'
fi
printf 'location=%s\n' "$location"
printf 'impact=%s\n' "$IMPACT_TEXT"
printf 'next_step=%s\n' "$NEXT_STEP_TEXT"

exit "$assertion_rc"
