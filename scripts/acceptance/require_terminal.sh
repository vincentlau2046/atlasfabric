#!/usr/bin/env bash
# Q01 D6（0.1.31 #136）：验收终态判据门——被测命令退出 0 且最后一个非空
# 输出行恰为 `PRODUCT-E2E PASS` 才判绿（F04：Mac 验收曾报错退出却返回 0；
# spec：失败/超时/缺末行均不得判绿）。
#
# 用法：require_terminal.sh <被测脚本及参数...>
#   REQUIRE_TERMINAL_TIMEOUT=秒  超时（默认 1800）
#
# 判定面：
#   退出 0 + 末行 PASS   → echo PRODUCT-E2E GATE: PASS，exit 0
#   退出 0 + 缺/错行     → F04 形，红（exit 1）
#   退出非零             → 红（exit 1）
#   超时                 → 红（exit 1；timeout(1) 缺席时看门狗旗标判定）
#
# 输出经临时文件回放（不经管道——0.1.29 教训：管道 tail 吞行/退出码）。
set -u
TIMEOUT_S="${REQUIRE_TERMINAL_TIMEOUT:-1800}"
if [ "$#" -lt 1 ]; then
  echo "usage: require_terminal.sh <cmd...>" >&2
  exit 2
fi
TMP_OUT="$(mktemp)"
FLAG="$(mktemp)"
trap 'rm -f "$TMP_OUT" "$FLAG"' EXIT

if command -v timeout >/dev/null 2>&1; then
  timeout "$TIMEOUT_S" "$@" >"$TMP_OUT" 2>&1
  RC=$?
  [ "$RC" -eq 124 ] && echo "TIMEOUT(${TIMEOUT_S}s)" >&2
else
  # 无 timeout(1) 平台：看门狗杀进程+旗标（旗标在=超时红，不依赖 kill 命中）
  "$@" >"$TMP_OUT" 2>&1 &
  CMD_PID=$!
  (
    sleep "$TIMEOUT_S" 2>/dev/null
    kill "$CMD_PID" 2>/dev/null
    echo timed-out >"$FLAG"
  ) &
  WD_PID=$!
  wait "$CMD_PID"
  RC=$?
  if [ -e "$FLAG" ]; then
    echo "TIMEOUT(${TIMEOUT_S}s)" >&2
    RC=124
  fi
  kill "$WD_PID" 2>/dev/null
  wait "$WD_PID" 2>/dev/null
fi

cat "$TMP_OUT"
LAST="$(grep -v '^[[:space:]]*$' "$TMP_OUT" | tail -1 || true)"
if [ "$RC" -ne 0 ]; then
  echo "PRODUCT-E2E GATE: 退出码=$RC 非零——红（F04 判据）" >&2
  exit 1
fi
if [ "$LAST" != "PRODUCT-E2E PASS" ]; then
  echo "PRODUCT-E2E GATE: 退出 0 但末行非 PRODUCT-E2E PASS——红（F04 形：无终态的零退出）" >&2
  exit 1
fi
echo "PRODUCT-E2E GATE: PASS"
exit 0
