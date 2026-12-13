# zsh 语义回归（#121 §3 darwin 套件；双端实害各一次的脚本面钉）：
# ① 行首 === 被 zsh equals-expansion 吞（0.1.26 链 Mac 实证—— AfroF helper 验证脚本 ===FULL=== 被吞）
# ② printf 反引号命令词被 shell 替换吞（#115 评审 PATCH 注）
# 评审 F2 修正：必须在 **zsh 实壳**内探测（bash 无此二坑，bash 里恒绿假覆盖）；
# zsh 缺席 → 如实 SKIP（归 Mac 手工清单）。
if ! command -v zsh >/dev/null 2>&1; then
  echo "SKIP zsh 语义回归（zsh 不在场——归手工验收清单）"
  return 0
fi
OUT1="$(zsh -c 'echo ===FULL===' 2>/dev/null | head -c 3)"
[ "$OUT1" = "===" ] || fail_exit "zsh equals-expansion 回归：行首 === 被吞（实得 [$OUT1]）"
OUT2="$(zsh -c 'printf "%s" `echo ok`' 2>/dev/null)"
[ -n "$OUT2" ] || fail_exit "zsh 反引号传递回归：命令词被吞"
pass "zsh 语义回归：=== 行首/反引号传递（darwin zsh 实壳）"
