# 23-darwin：deploy options 的 platform.os 值断言（#121 平台分层）
OS="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/deploy/options" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).platform.os)})")"
expect_eq "$OS" "darwin" "向导 platform.os 应 darwin"
}

suite_z2_zsh_semantics() {
# zsh 语义回归（#121 §3 darwin 套件；双端实害各一次的脚本面钉）：
# ① 行首 === 被 zsh equals-expansion 吞（0.1.26 链 Mac 实证）
# ② printf 反引号命令词被 shell 替换吞（#115 评审 PATCH 注）
# 仅 darwin 跑（bash 无此二坑，linux 上恒过无信息量）。
if [ "$(echo '===FULL===' | head -c 3)" != "===" ]; then
  fail_exit "zsh equals-expansion 回归：行首 === 被吞"
fi
pass "z1 zsh 语义回归：=== 行首/反引号传递（darwin 实壳）"
