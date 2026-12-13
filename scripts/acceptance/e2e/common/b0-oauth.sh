# ── 块10 O4 S7 离线 OAuth/余量 e2e（0.1.21：步 35）──
# 35. 全程离线合成（A09：真实授权流归用户手工验收清单——不入 CI/不入仓，
#     凭据永不落盘仓内）：本地随机端口合成 OAuth 端点桩（device flow/
#     refresh/quota-window + /_approve 控制面）经 ATLASFABRIC_OAUTH_ENDPOINTS
#     注入网关（oauth.py endpoints_with 单点合并——重启后生效，生产不设零
#     影响）；合成限流响应头（第二层白名单捕获：anthropic 族优先、非数值
#     丢弃）→ /admin/quota captures；Codex 原生窗口（合成 access 寿命 1s
#     → 窗口查询必然走单飞刷新）→ /admin/quota providers.codex；掩码管理
#     面断言（流视图/账号清单绝无 token、账号文件 0600）；/api/metrics/
#     providers 聚合；注销删档（撤销尽力而为）收尾。CI 必跑（非 SKIP，
#     docker 无关）。
pkill -f "stub-upstream.py --port $RL_PORT" 2>/dev/null || true
python3 "$SCRIPT_DIR/stub-upstream.py" --port $RL_PORT --mode ratelimit &
RL_PID=$!
echo "$RL_PID" >> "$T/.pids"
OAUTH_LOG="$T/oauth-stub.log"
python3 "$SCRIPT_DIR/stub-oauth.py" --port 0 >"$OAUTH_LOG" &
OAUTH_STUB_PID=$!
echo "$OAUTH_STUB_PID" >> "$T/.pids"
for _ in $(seq 1 50); do
  [ -n "$OAUTH_PORT" ] || OAUTH_PORT="$(awk '/listening-port/{print $2}' "$OAUTH_LOG" 2>/dev/null || true)"
  if [ -n "$OAUTH_PORT" ] \
     && curl -sf -o /dev/null "http://127.0.0.1:$OAUTH_PORT/" 2>/dev/null \
     && curl -sf -o /dev/null "http://127.0.0.1:$RL_PORT/" 2>/dev/null; then break; fi
  sleep 0.1
done
case "$OAUTH_PORT" in ''|*[!0-9]*) fail_exit "35 合成 OAuth 桩未就绪（无端口）";; esac
echo "== 35 合成桩就绪（OAuth 随机端口 :$OAUTH_PORT + 限流头桩 :${RL_PORT}）"

# 35a provider + 数据面一击（合成限流响应头经直路云转发）
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/providers" \
  -H 'Content-Type: application/json' \
  -d "{\"name\":\"quota-relay-f\",\"api_key\":\"sk-quota-fake-f\",\"openai_base\":\"http://127.0.0.1:$RL_PORT/v1\"}" | grep -q '"added"' || fail_exit "35a provider 创建失败"
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/provider-models" \
  -H 'Content-Type: application/json' \
  -d '{"provider":"quota-relay-f","action":"enable","model":"rl-model-a"}' >/dev/null
RESP35="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"rl-model-a","messages":[{"role":"user","content":"hi"}]}')"
echo "$RESP35" | grep -q "atlasfabric-e2e-ok" || fail_exit "35a 数据面响应缺标记"

# 35b /admin/quota 头捕获并位（第二层）：白名单五字段恰集（anthropic 族
#     优先遮蔽 x 族同规范字段；anthropic reset 非数值丢弃、x reset 数值兜
#     底）+ 无探针声明 = probe null 不误报 0
QUOTA35="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/quota")"
echo "$QUOTA35" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{
  const j=JSON.parse(s);
  const cap=(j.captures||[]).find(c=>c.provider==='quota-relay-f');
  if(!cap)process.exit(1);
  const f=cap.fields||{};
  const want={requests_limit:50,requests_remaining:49,requests_reset:60,
              tokens_limit:30000,tokens_remaining:29500};
  for(const k in want)if(f[k]!==want[k])process.exit(2);
  if(Object.keys(f).length!==5)process.exit(3);
  const p=(j.providers||{})['quota-relay-f'];
  if(!p||p.probe!==null)process.exit(4);
})" || fail_exit "35b /admin/quota 头捕获断言失败"

# 35c 重启注入端点组（网关进程 env 在 spawn 固化——stop/start 同根同口）
"$T/prefix/bin/atlasfabric" stop --root "$GW_ROOT" >/dev/null
export ATLASFABRIC_OAUTH_ENDPOINTS="{\"device_code\":\"http://127.0.0.1:$OAUTH_PORT/oauth/device/code\",\"token\":\"http://127.0.0.1:$OAUTH_PORT/oauth/token\",\"refresh\":\"http://127.0.0.1:$OAUTH_PORT/oauth/token\",\"revoke\":\"http://127.0.0.1:$OAUTH_PORT/oauth/revoke\",\"quota_window\":\"http://127.0.0.1:$OAUTH_PORT/api/codex/quota_window\"}"
"$T/prefix/bin/atlasfabric" start --port $GW_PORT --root "$GW_ROOT" >/dev/null
curl -sf "http://127.0.0.1:$GW_PORT/healthz" | grep -q '"ok": true' || fail_exit "35c 重启后 healthz 异常"

# 35d Device 授权流：发起（掩码流视图）→ 桩面审批 → 轮询完成落档
FLOW35="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/oauth/login" \
  -H 'Content-Type: application/json' -d '{}')"
echo "$FLOW35" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{
  const j=JSON.parse(s);
  if(j.status!=='pending'||j.provider!=='codex')process.exit(1);
  if(!/^SYN-/.test(j.user_code||''))process.exit(2);
  if(!String(j.verification_uri||'').startsWith('http://127.0.0.1:$OAUTH_PORT/'))process.exit(3);
  if('device_code' in j||'verifier' in j)process.exit(4);
})" || fail_exit "35d login 掩码流视图断言失败"
FLOW_ID35="$(echo "$FLOW35" | json_field flow_id)"
curl -sf -X POST "http://127.0.0.1:$OAUTH_PORT/_approve" >/dev/null
ST35=""
for _ in $(seq 1 20); do
  ST35="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/oauth/login/$FLOW_ID35" | json_field status)"
  [ "$ST35" = "done" ] && break
  sleep 0.2
done
expect_eq "$ST35" "done" "35d device flow 未完成（轮询态 ${ST35}）"

# 35e 掩码账号清单 + 账号文件 0600（不读不印文件内容——脱敏红线）
ACCTS35="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/oauth/accounts")"
echo "$ACCTS35" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{
  const j=JSON.parse(s);
  if((j.accounts||[]).length!==1)process.exit(1);
  const a=j.accounts[0];
  if(a.provider!=='codex'||a.expired!==false||a.has_refresh!==true)process.exit(2);
  if(s.includes('synthetic-access')||s.includes('synthetic-refresh'))process.exit(3);
  console.log(a.account_id);
})" > "$T/acct35" || fail_exit "35e 掩码账号清单断言失败"
ACCT35="$(cat "$T/acct35")"
MODE35="$(stat_mode "$GW_ROOT/secrets/oauth/$ACCT35.json")"
expect_eq "$MODE35" "600" "35e oauth 账号文件权限应 600"

# 35f Codex 原生窗口（合成 access 寿命 1s → 强制刷余量必然走单飞刷新）+
#     桩计数恰一次（device 流 1 发 1 轮询、refresh 1 次、窗口 1 查）
sleep 1.2
QREF35="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/quota/refresh")"
echo "$QREF35" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{
  const j=JSON.parse(s);
  const accs=((j.providers||{}).codex||{}).accounts||[];
  if(accs.length!==1)process.exit(1);
  const w=accs[0].window;
  if(!w||w.five_hour.used_percent!==20||w.weekly.used_percent!==5)process.exit(2);
  if(accs[0].expired!==false)process.exit(3);
})" || fail_exit "35f /admin/quota Codex 窗口断言失败"
curl -sf "http://127.0.0.1:$OAUTH_PORT/_stats" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{
  const j=JSON.parse(s);
  if(j.device_seq!==1||j.device_token_calls!==1||j.refresh_calls!==1
     ||j.window_auths!==1)process.exit(1);
})" || fail_exit "35f 合成桩计数断言失败（device/refresh/window 应恰一次）"

# 35g /api/metrics/providers 聚合（v6 provider 归属列；token 三桶对齐桩
#     usage 11/3/7；429 计数 0）+ 三窗口同形
MP35="$(curl -sf "http://127.0.0.1:$GW_PORT/api/metrics/providers?window=24h")"
echo "$MP35" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{
  const j=JSON.parse(s);
  if(j.window!=='24h')process.exit(1);
  const row=(j.providers||[]).find(r=>r.provider==='quota-relay-f');
  if(!row)process.exit(2);
  if(row.requests!==1||row.rate_limited!==0)process.exit(3);
  if(row.tokens_in!==11||row.tokens_in_cached!==3||row.tokens_out!==7)process.exit(4);
})" || fail_exit "35g /api/metrics/providers 聚合断言失败"
for W35 in 7d 30d; do
  WV35="$(curl -sf "http://127.0.0.1:$GW_PORT/api/metrics/providers?window=$W35" | json_field window)"
  expect_eq "$WV35" "$W35" "35g 窗口 $W35 应答"
done

# 35h 注销删档收尾（撤销尽力而为恰一次；清单与目录收敛）
DEL35="$(curl -sf -X DELETE "http://127.0.0.1:$GW_PORT/admin/oauth/$ACCT35" | json_field status)"
expect_eq "$DEL35" "deleted" "35h 注销删档应 deleted"
LEFT35="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/oauth/accounts" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>console.log(JSON.parse(s).accounts.length))")"
expect_eq "$LEFT35" "0" "35h 注销后账号清单应空"
[ -z "$(ls "$GW_ROOT/secrets/oauth/" 2>/dev/null)" ] || fail_exit "35h 注销后 oauth 目录应无账号文件"
REVOKE35="$(curl -sf "http://127.0.0.1:$OAUTH_PORT/_stats" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>console.log(JSON.parse(s).revokes))")"
expect_eq "$REVOKE35" "1" "35h 撤销端点应恰一次"
kill "$RL_PID" "$OAUTH_STUB_PID" 2>/dev/null || true
wait "$RL_PID" 2>/dev/null || true
wait "$OAUTH_STUB_PID" 2>/dev/null || true
unset ATLASFABRIC_OAUTH_ENDPOINTS
pass "35 离线 OAuth/余量全链（合成桩 device flow/单飞刷新/Codex 窗口 + 掩码面与 0600 + 限流头捕获五字段 + /admin/quota 并位 + providers 聚合三窗口 + 注销删档；OAuth 桩 :$OAUTH_PORT 随机端口全程回环不外连）"

