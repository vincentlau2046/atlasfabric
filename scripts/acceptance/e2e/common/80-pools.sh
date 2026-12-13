# 30. 池数据面全链（R9）：双 stub 建池 → dry-run 与实发落点显式相等（评审增补）
#     → 调序后命中新序（同步层代令牌驱动）→ 杀首选：priority_failover 按序切 /
#     first_only 不改投（B 桩计数不变证）→ 429 Retry-After 同目标重试后切 →
#     400 终止不回落 → 409 竞争零写入。429 假时钟语义在单测层 FakeClock 验收；
#     tgz 制品级以真时间轴 Retry-After:1 观测同款动作表路径。
pkill -f "stub-upstream.py --port $PF_PORT" 2>/dev/null || true
pkill -f "stub-upstream.py --port $FO_PORT" 2>/dev/null || true
sleep 0.3
python3 "$SCRIPT_DIR/stub-upstream.py" --port $PF_PORT --mode healthy &
STUB_PF_PID=$!
python3 "$SCRIPT_DIR/stub-upstream.py" --port $FO_PORT --mode healthy &
STUB_FO_PID=$!
for p in $PF_PORT $FO_PORT; do
  for _ in $(seq 1 50); do
    curl -sf -o /dev/null "http://127.0.0.1:$p/" 2>/dev/null && break
    sleep 0.1
  done
done
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/providers" \
  -H 'Content-Type: application/json' \
  -d "{\"name\":\"pool-relay-a\",\"api_key\":\"sk-pool-fake-a\",\"openai_base\":\"http://127.0.0.1:$PF_PORT/v1\"}" | grep -q '"added"' || fail_exit "30 provider a 失败"
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/providers" \
  -H 'Content-Type: application/json' \
  -d "{\"name\":\"pool-relay-b\",\"api_key\":\"sk-pool-fake-b\",\"openai_base\":\"http://127.0.0.1:$FO_PORT/v1\"}" | grep -q '"added"' || fail_exit "30 provider b 失败"
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/provider-models" \
  -H 'Content-Type: application/json' \
  -d '{"provider":"pool-relay-a","action":"enable","model":"pool-model-a"}' >/dev/null
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/provider-models" \
  -H 'Content-Type: application/json' \
  -d '{"provider":"pool-relay-b","action":"enable","model":"pool-model-b"}' >/dev/null
POOL_REV="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/pools" | json_field revision)"
PUT30="$(curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/pools" \
  -H 'Content-Type: application/json' \
  -d '{"expected_revision":'"$POOL_REV"',"pools":{
    "fabric-pf":{"enabled":true,"strategy":"priority_failover","allowed_locations":["cloud"],"allow_cross_location":false,"max_attempts":3,"deadline_ms":60000,"candidates":[
      {"id":"c1","priority":1,"kind":"cloud","provider":"pool-relay-a","model_id":"pool-model-a"},
      {"id":"c2","priority":2,"kind":"cloud","provider":"pool-relay-b","model_id":"pool-model-b"}]},
    "fabric-fo":{"enabled":true,"strategy":"first_only","allowed_locations":["cloud"],"allow_cross_location":false,"max_attempts":3,"deadline_ms":60000,"candidates":[
      {"id":"c3","priority":1,"kind":"cloud","provider":"pool-relay-a","model_id":"pool-model-a"},
      {"id":"c4","priority":2,"kind":"cloud","provider":"pool-relay-b","model_id":"pool-model-b"}]}}}' \
  | json_field revision)"
expect_eq "$PUT30" "$((POOL_REV + 1))" "30 pools PUT revision"
# 30a dry-run 与实发落点显式相等（评审增补）：chosen 候选 id == 实发记账候选 id
DRY30="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/pools/dry-run" \
  -H 'Content-Type: application/json' -d '{"pool":"fabric-pf","protocol":"openai"}' \
  | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log([j.chosen&&j.chosen.id,j.decisions.length,String(j.error)].join(' '))})")"
expect_eq "$DRY30" "c1 2 null" "30a dry-run 决策表缺项"
curl -sf -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"fabric-pf","messages":[{"role":"user","content":"hi"}]}' \
  | grep -q "atlasfabric-e2e-ok" || fail_exit "30a 池实发响应异常"
ROW30_CODE="$(curl -sS -o "$T/row30.json" -w '%{http_code}' "http://127.0.0.1:$GW_PORT/api/requests?limit=3")" || true
[ "$ROW30_CODE" = "200" ] || fail_exit "30a GET /api/requests 状态 ${ROW30_CODE}（体：$(head -c 400 "$T/row30.json" 2>/dev/null)）"
ROW30="$(node -e "const j=JSON.parse(require('fs').readFileSync('$T/row30.json','utf8'));const r=j.requests[0];console.log([r.model,r.upstream,r.status].join(' '))")"
# A-PS3（0.1.17）：请求账 model 列记物理目标（cloud=provider/model_id），
# 池逻辑名在 upstream=pool:<候选> 与 pool_summary——物理落点可见语义保持
expect_eq "$ROW30" "pool-relay-a/pool-model-a pool:c1 200" "30a 实发记账缺项"
# 相等断言：dry-run chosen（c1）== 实发落点（pool:c1）
[ "$(echo "$DRY30" | cut -d' ' -f1)" = "$(echo "$ROW30" | cut -d' ' -f2 | sed 's/^pool://')" ] \
  || fail_exit "30a dry-run 落点与实发不相等（评审增补断言）"
pass "30a 建池 + dry-run==实发显式相等"
# 30b 调序（同步层代令牌驱动：token 变更 → 下一请求命中新序）
TOK30A="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/config/version" | json_field config_version)"
REV30B="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/pools" | json_field revision)"
curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/pools" \
  -H 'Content-Type: application/json' \
  -d '{"expected_revision":'"$REV30B"',"pools":{
    "fabric-pf":{"enabled":true,"strategy":"priority_failover","allowed_locations":["cloud"],"allow_cross_location":false,"max_attempts":3,"deadline_ms":60000,"candidates":[
      {"id":"c2","priority":1,"kind":"cloud","provider":"pool-relay-b","model_id":"pool-model-b"},
      {"id":"c1","priority":2,"kind":"cloud","provider":"pool-relay-a","model_id":"pool-model-a"}]},
    "fabric-fo":{"enabled":true,"strategy":"first_only","allowed_locations":["cloud"],"allow_cross_location":false,"max_attempts":3,"deadline_ms":60000,"candidates":[
      {"id":"c3","priority":1,"kind":"cloud","provider":"pool-relay-a","model_id":"pool-model-a"},
      {"id":"c4","priority":2,"kind":"cloud","provider":"pool-relay-b","model_id":"pool-model-b"}]}}}' >/dev/null
TOK30B="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/config/version" | json_field config_version)"
[ "$TOK30A" != "$TOK30B" ] || fail_exit "30b 池 PUT 后代令牌未变更（同步层驱动失效）"
ROW30B="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"fabric-pf","messages":[{"role":"user","content":"hi"}]}' >/dev/null; \
  curl -sf "http://127.0.0.1:$GW_PORT/api/requests?limit=3" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).requests[0].upstream)})")"
expect_eq "$ROW30B" "pool:c2" "30b 调序后应命中新首选"
pass "30b 调序 + 同步层代令牌变更 + 新落点命中"
# 30c 杀首选：priority_failover 按序切 / first_only 不改投（B 桩计数不变证）
kill "$STUB_PF_PID" 2>/dev/null || true
wait "$STUB_PF_PID" 2>/dev/null || true
ROW30C="$(curl -s -o "$T/pf30c" -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"fabric-pf","messages":[{"role":"user","content":"hi"}]}')"
expect_eq "$ROW30C" "200" "30c priority_failover 首选死应切 c2"
grep -q "atlasfabric-e2e-ok" "$T/pf30c" || fail_exit "30c 切换响应体异常"
CNT_B0="$(curl -sf "http://127.0.0.1:$FO_PORT/__count" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).requests)})")"
CODE_FO="$(curl -s -o "$T/fo30c" -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"fabric-fo","messages":[{"role":"user","content":"hi"}]}')"
expect_eq "$CODE_FO" "503" "30c first_only 首选死应 503 不改投"
CNT_B1="$(curl -sf "http://127.0.0.1:$FO_PORT/__count" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).requests)})")"
expect_eq "$CNT_B0" "$CNT_B1" "30c first_only 不得改投第二候选（B 计数不变）"
pass "30c 杀首选：pf 按序切 200 / fo 不改投 503（计数证）"
# 30d 429 Retry-After：同目标重试 ≤1 后切（真时间轴 Retry-After:1）。
# 冷却注记：30c 连接失败已给 c1 指纹（cloud:pool-relay-a）冷却——本相以
# 新 provider（pool-relay-c → 同端口 9190）取新指纹做首候选，验证动作表。
python3 "$SCRIPT_DIR/stub-upstream.py" --port $PF_PORT --mode always-429 &
STUB_PF_PID=$!
for _ in $(seq 1 50); do
  curl -sf -o /dev/null "http://127.0.0.1:$PF_PORT/" 2>/dev/null && break
  sleep 0.1
done
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/providers" \
  -H 'Content-Type: application/json' \
  -d "{\"name\":\"pool-relay-c\",\"api_key\":\"sk-pool-fake-c\",\"openai_base\":\"http://127.0.0.1:$PF_PORT/v1\"}" | grep -q '"added"' || fail_exit "30d provider c 失败"
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/provider-models" \
  -H 'Content-Type: application/json' \
  -d '{"provider":"pool-relay-c","action":"enable","model":"pool-model-a"}' >/dev/null
REV30D="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/pools" | json_field revision)"
curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/pools" \
  -H 'Content-Type: application/json' \
  -d '{"expected_revision":'"$REV30D"',"pools":{
    "fabric-pf":{"enabled":true,"strategy":"priority_failover","allowed_locations":["cloud"],"allow_cross_location":false,"max_attempts":3,"deadline_ms":60000,"candidates":[
      {"id":"c5","priority":1,"kind":"cloud","provider":"pool-relay-c","model_id":"pool-model-a"},
      {"id":"c2","priority":2,"kind":"cloud","provider":"pool-relay-b","model_id":"pool-model-b"}]},
    "fabric-fo":{"enabled":true,"strategy":"first_only","allowed_locations":["cloud"],"allow_cross_location":false,"max_attempts":3,"deadline_ms":60000,"candidates":[
      {"id":"c3","priority":1,"kind":"cloud","provider":"pool-relay-a","model_id":"pool-model-a"},
      {"id":"c4","priority":2,"kind":"cloud","provider":"pool-relay-b","model_id":"pool-model-b"}]}}}' >/dev/null
CODE_429="$(curl -s -o "$T/pf429" -w '%{http_code}' --max-time 20 -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"fabric-pf","messages":[{"role":"user","content":"hi"}]}')"
expect_eq "$CODE_429" "200" "30d 429 同目标重试后应切 c2 得 200"
CNT_A429="$(curl -sf "http://127.0.0.1:$PF_PORT/__count" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).requests)})")"
expect_eq "$CNT_A429" "2" "30d 同目标重试应恰 2 次触达 A 桩（初次+重试）"
ROW30D="$(curl -sf "http://127.0.0.1:$GW_PORT/api/requests?limit=3" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).requests[0].upstream)})")"
expect_eq "$ROW30D" "pool:c2" "30d 429 相记账应落 c2"
pass "30d 429 Retry-After 同目标重试后按序切"
# 30e 400 终止不回落：A 桩恒 400 → 客户端 400，B 桩零触达。
# 冷却注记：30d 终局 429 已给 c5 指纹冷却——本相以新 provider
# （pool-relay-d → 同端口 9190）取新指纹做首候选（400 终止类须在链首）。
kill "$STUB_PF_PID" 2>/dev/null || true
wait "$STUB_PF_PID" 2>/dev/null || true
python3 "$SCRIPT_DIR/stub-upstream.py" --port $PF_PORT --mode always-400 &
STUB_PF_PID=$!
for _ in $(seq 1 50); do
  curl -sf -o /dev/null "http://127.0.0.1:$PF_PORT/" 2>/dev/null && break
  sleep 0.1
done
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/providers" \
  -H 'Content-Type: application/json' \
  -d "{\"name\":\"pool-relay-d\",\"api_key\":\"sk-pool-fake-d\",\"openai_base\":\"http://127.0.0.1:$PF_PORT/v1\"}" | grep -q '"added"' || fail_exit "30e provider d 失败"
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/provider-models" \
  -H 'Content-Type: application/json' \
  -d '{"provider":"pool-relay-d","action":"enable","model":"pool-model-a"}' >/dev/null
REV30E="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/pools" | json_field revision)"
curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/pools" \
  -H 'Content-Type: application/json' \
  -d '{"expected_revision":'"$REV30E"',"pools":{
    "fabric-pf":{"enabled":true,"strategy":"priority_failover","allowed_locations":["cloud"],"allow_cross_location":false,"max_attempts":3,"deadline_ms":60000,"candidates":[
      {"id":"c6","priority":1,"kind":"cloud","provider":"pool-relay-d","model_id":"pool-model-a"},
      {"id":"c2","priority":2,"kind":"cloud","provider":"pool-relay-b","model_id":"pool-model-b"}]},
    "fabric-fo":{"enabled":true,"strategy":"first_only","allowed_locations":["cloud"],"allow_cross_location":false,"max_attempts":3,"deadline_ms":60000,"candidates":[
      {"id":"c3","priority":1,"kind":"cloud","provider":"pool-relay-a","model_id":"pool-model-a"},
      {"id":"c4","priority":2,"kind":"cloud","provider":"pool-relay-b","model_id":"pool-model-b"}]}}}' >/dev/null
CNT_B2="$(curl -sf "http://127.0.0.1:$FO_PORT/__count" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).requests)})")"
CODE_400="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"fabric-pf","messages":[{"role":"user","content":"hi"}]}')"
expect_eq "$CODE_400" "400" "30e 400 终止类应原样返回不回落"
CNT_B3="$(curl -sf "http://127.0.0.1:$FO_PORT/__count" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).requests)})")"
expect_eq "$CNT_B2" "$CNT_B3" "30e 400 终止不得触达第二候选（B 计数不变）"
pass "30e 400 终止不回落（B 计数证）"
# 30f 409 竞争零写入：陈旧 expected_revision → 409 revision_conflict 携 current
STALE_REV=$(( $(curl -sf "http://127.0.0.1:$GW_PORT/admin/pools" | json_field revision) - 1 ))
CODE_409P="$(curl -s -o "$T/pools409" -w '%{http_code}' -X PUT "http://127.0.0.1:$GW_PORT/admin/pools" \
  -H 'Content-Type: application/json' \
  -d '{"expected_revision":'"$STALE_REV"',"pools":{}}')"
expect_eq "$CODE_409P" "409" "30f 陈旧 revision 应 409"
node -e "const j=JSON.parse(require('fs').readFileSync('$T/pools409','utf8'));if(j.error!=='revision_conflict'||typeof j.current_revision!=='number')process.exit(1)" || fail_exit "30f 409 体缺 revision_conflict/current_revision"
STRAT_NOW="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/pools" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).pools['fabric-pf'].strategy)})")"
expect_eq "$STRAT_NOW" "priority_failover" "30f 409 后配置应零写入"
pass "30f 409 竞争零写入（conflict 携 current）"
kill "$STUB_PF_PID" "$STUB_FO_PID" 2>/dev/null || true
wait "$STUB_PF_PID" "$STUB_FO_PID" 2>/dev/null || true
pass "30 池数据面全链（dry-run==实发/调序/按序切/不改投/429 重试后切/400 不回落/409 零写入）"

# ── 块5a 生命周期硬化（0.1.16：步 31）──
