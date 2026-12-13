# 23-linux：deploy options 的 platform.os 值断言（#121 平台分层——common 只断形状）
OS="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/deploy/options" | json_field os 2>/dev/null)"
# json_field 取顶层字段；os 在 platform 下——用 node 直取
OS="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/deploy/options" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).platform.os)})")"
expect_eq "$OS" "linux" "向导 platform.os 应 linux"
