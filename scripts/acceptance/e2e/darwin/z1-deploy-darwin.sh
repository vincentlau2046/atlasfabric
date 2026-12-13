# 23-darwin：deploy options 的平台 os 字段值断言（#121 平台分层）
OS="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/deploy/options" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).platform.os)})")"
expect_eq "$OS" "darwin" "向导平台 os 字段应 darwin"
pass "23-darwin deploy options 平台 os 字段（分层拆出断言）"
