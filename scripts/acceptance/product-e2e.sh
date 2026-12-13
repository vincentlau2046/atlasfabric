#!/usr/bin/env bash
# 产品候选包 e2e 验收编排器（#121 e2e 平台分层实施：单体 1577 行收敛至此）。
# 职责（裁决 §2）：环境探测 → 套件选择 → 台账汇总。自身零业务断言。
# 用法：bash scripts/acceptance/product-e2e.sh [tgz路径]
# 结构：e2e/lib.sh（账本+helpers）/ e2e/fixtures.sh（公共 fixtures）/
#       e2e/common/*.sh（双端必须同绿；禁读 uname——CI lint 钉）/
#       e2e/<PLATFORM>/*.sh（仅本平台跑）/ 另一平台逐文件 SKIP(platform) 入台账。
# 门禁口径（#121 §5）：common 双端全绿 + 各自平台套件全绿；SKIP(platform)
# 不算绿也不算红，单独列示。退出码 = FAIL 数（0=全绿）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
E2E_DIR="$SCRIPT_DIR/e2e"

# ---- 环境探测（唯一允许读 uname 的位置）----
case "$(uname -s | tr '[:upper:]' '[:lower:]')" in
  darwin) PLATFORM="darwin" ;;
  linux)  PLATFORM="linux" ;;
  *) echo "FATAL: 未知平台 $(uname -s)" >&2; exit 2 ;;
esac
OTHER_PLATFORM=$([ "$PLATFORM" = "linux" ] && echo darwin || echo linux)
echo "== e2e platform: $PLATFORM（tgz 见 fixtures 输出）"

# ---- fixtures（T/端口/trap——父壳层）+ 库（账本+helpers）----
source "$E2E_DIR/fixtures.sh"
source "$E2E_DIR/lib.sh"

# ---- 套件执行：子壳隔离（set -e 止于本套件），账本经 $T/.ledger 过墙 ----
# fail_exit=子壳内 source 顶层 return（rc≠0，fail 已落账）；裸命令炸=set -e
# 止住（rc≠0，编排器补账）。两种失败都只计当前套件，继续下一套件。
run_suite_file() {
  CURRENT_SUITE="$(basename "$1")"
  export CURRENT_SUITE
  set +e
  ( set -ea; source "$E2E_DIR/lib.sh"; source "$1"; declare -px > "$T/.env.last" )
  rc=$?
  set -e
  echo "== suite $CURRENT_SUITE rc=$rc"
  if [ "$rc" -ne 0 ]; then
    last_suite="$(tail -n1 "$T/.ledger/fail" 2>/dev/null | cut -d'|' -f1)"
    [ "$last_suite" = "$CURRENT_SUITE" ] || \
      printf '%s|套件 rc=%s（set -e 止住，未走 fail_exit）\n' "$CURRENT_SUITE" "$rc" >> "$T/.ledger/fail"
  fi
  # 跨套件状态过墙（通用）：套件内全部赋值经 set -a 导出并快照，父壳回灌。
  # 回灌 source 在主循环顶层执行（函数内 declare -x = 局部，return 即弃）。
    if [ -f "$T/.gwroot" ]; then GW_ROOT="$(cat "$T/.gwroot")"; export GW_ROOT; fi
  return 0
}

echo "== 套件：common（双端必须同绿）"
# 跨套件状态过墙：回灌必须在**主循环顶层**——bash 语义：函数内的 declare -x
# （dump 行）=函数局部，return 即弃；顶层 source 的 declare=全局持久。
# （GW_ROOT 跨套件丢失 55/3→5/14 回归的根因——M1 教训同型：实证先于推断。）
for f in $(ls "$E2E_DIR"/common/*.sh | sort); do run_suite_file "$f"; source "$T/.env.last" 2>/dev/null || true; done

echo "== 套件：$PLATFORM（本平台）"
for f in $(ls "$E2E_DIR/$PLATFORM"/*.sh 2>/dev/null | sort); do run_suite_file "$f"; source "$T/.env.last" 2>/dev/null || true; done

echo "== 套件：$OTHER_PLATFORM（异平台——SKIP(platform) 入台账）"
for f in $(ls "$E2E_DIR/$OTHER_PLATFORM"/*.sh 2>/dev/null | sort); do skip_platform "$(basename "$f")"; done

# ---- 汇总（账本读回；退出码 = FAIL 数）----
PASS_N="$(grep -c . "$T/.ledger/pass" 2>/dev/null || true)"
FAIL_N="$(grep -c . "$T/.ledger/fail" 2>/dev/null || true)"
SKIP_N="$(grep -c . "$T/.ledger/skip" 2>/dev/null || true)"
echo "== 台账：PASS $PASS_N / FAIL $FAIL_N / SKIP(platform) $SKIP_N"
if [ "$FAIL_N" -gt 0 ]; then
  echo "== FAIL 明细：" >&2
  cat "$T/.ledger/fail" >&2
fi
if [ "$FAIL_N" -eq 0 ]; then
  echo "PRODUCT-E2E PASS"
else
  echo "PRODUCT-E2E FAIL（$FAIL_N）" >&2
fi
exit "$FAIL_N"
