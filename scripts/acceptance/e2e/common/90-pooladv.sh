# 31. stub 异常注入：switch 失败自动回滚 / 卸包孤儿收敛 / 配置漂移不重启
ENG1_PORT=9187
ENG3_PORT=9189
# 31a switch 失败自动回滚：e1 healthy 起 → switch 到 e3（hang，ready_timeout=3）
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/engines/e1/start" >/dev/null
SW31="$(curl -s -o "$T/sw31" -w '%{http_code}' --max-time 20 -X POST "http://127.0.0.1:$GW_PORT/admin/engines/switch" \
  -H 'Content-Type: application/json' -d '{"target":"e3"}')"
expect_eq "$SW31" "502" "31a switch 到 hang 引擎期望 502 engine_start_failed"
node -e "const j=JSON.parse(require('fs').readFileSync('$T/sw31','utf8'));const rb=(j.rollback||[]).find(r=>r.engine==='e1');if(!rb||rb.status!=='succeeded')process.exit(1)" || fail_exit "31a 回滚清单缺 e1 succeeded"
OWN31="$(curl -sf "http://127.0.0.1:$GW_PORT/api/engines" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).engines.e1.ownership)})")"
expect_eq "$OWN31" "owned" "31a 回滚后旧引擎应重新 owned"
pass "31a switch 失败自动回滚（rollback e1 succeeded + 旧引擎 owned）"
# 31b 孤儿卸载收敛：注入 packs-state removing + 引擎声明 → reconcile 摘净
PROF31="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/engines" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log(j.revision+' '+JSON.stringify(j.engines))})")"
REV31="$(echo "$PROF31" | cut -d' ' -f1)"
ENGS31="$(echo "$PROF31" | cut -d' ' -f2-)"
echo "$ENGS31" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const e=JSON.parse(s);e['llm.stub-echo']={type:'generic',models:['stub-pack-model'],port:9195,gpu_role:'none',launch:{argv:['x']}};require('fs').writeFileSync('$T/eng31.json',JSON.stringify({expected_revision:Number(process.argv[1]),engines:e}))})" "$REV31" || fail_exit "31b 夹具构造失败"
curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/engines" -H 'Content-Type: application/json' -d @"$T/eng31.json" >/dev/null
python3 - "$GW_ROOT" <<'PY'
import json, sys
p = sys.argv[1] + "/data/packs-state.json"
json.dump({"packs": {"llm.stub-echo": {"pack_id": "llm.stub-echo",
            "status": "removing", "stage": "removing",
            "engine_spec": {"type": "generic", "models": ["stub-pack-model"],
                            "port": 9195, "gpu_role": "none",
                            "launch": {"argv": ["x"]}}}}}, open(p, "w"))
PY
CODE503="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H 'Authorization: Bearer sk-e2e-local-0000000000000000' -H 'Content-Type: application/json' \
  -d '{"model":"stub-pack-model","messages":[]}')"
expect_eq "$CODE503" "503" "31b 孤儿 removing 窗口数据面应 503 pack_uninstalling"
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/ops/reconcile" | grep -q "converged to removed" || fail_exit "31b reconcile 未收敛孤儿卸载"
GONE31="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/engines" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(String('llm.stub-echo' in JSON.parse(s).engines))})")"
expect_eq "$GONE31" "false" "31b 收敛后包引擎声明应摘除"
STATE31="$(node -e "const j=JSON.parse(require('fs').readFileSync('$GW_ROOT/data/packs-state.json','utf8'));console.log(j.packs['llm.stub-echo'].status)")"
expect_eq "$STATE31" "removed" "31b 孤儿记录应收敛 removed"
pass "31b 卸包孤儿收敛（reconcile：removed + 声明摘除）"
# 31c 配置漂移不重启：owned 引擎 PUT 改声明 → pid 不变 + 漂移事件
PID31A="$(curl -sf "http://127.0.0.1:$GW_PORT/api/engines" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).engines.e1.pid)})")"
PROF31C="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/engines" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log(j.revision+' '+JSON.stringify(j.engines))})")"
REV31C="$(echo "$PROF31C" | cut -d' ' -f1)"
echo "$PROF31C" | cut -d' ' -f2- | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const e=JSON.parse(s);e.e1.models=['engine-model-1-drifted'];require('fs').writeFileSync('$T/eng31c.json',JSON.stringify({expected_revision:Number(process.argv[1]),engines:e}))})" "$REV31C" || fail_exit "31c 夹具构造失败"
curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/engines" -H 'Content-Type: application/json' -d @"$T/eng31c.json" >/dev/null
PID31B="$(curl -sf "http://127.0.0.1:$GW_PORT/api/engines" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const e=JSON.parse(s).engines.e1;console.log(e.ownership+':'+e.pid)})")"
expect_eq "$PID31B" "owned:$PID31A" "31c 声明漂移不得重启 owned 引擎"
curl -sf "http://127.0.0.1:$GW_PORT/api/anomalies?limit=50" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);const hit=j.events.some(e=>e.category==='config'&&(e.message||'').includes('漂移'));if(!hit)process.exit(1)})" || fail_exit "31c 缺漂移诊断事件"
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/engines/e1/stop" >/dev/null
pass "31c 配置漂移不重启（pid 保持）+ 漂移诊断事件"

# ── 块7 O1 S4 池同端口双入口冒烟（0.1.18：步 32）──
# 32. /pool/<name>/v1/... 路径前缀入口：请求体写死 model 名不改道、转发命中
#     池候选（上游改写目标模型名）+ 记账固定路由模板与可信物理目标（块7 O1
#     安全评审收口；原请求名只在 pool_summary.requested_model）+ 池过滤模型
#     视图 + 未知池 unknown_pool 400（错误语义对齐既有池面）。步号顺延，
#     不触步 30/31 既有断言。
pkill -f "stub-upstream.py --port $DUAL_PORT" 2>/dev/null || true
python3 "$SCRIPT_DIR/stub-upstream.py" --port $DUAL_PORT --mode healthy &
STUB_DUAL_PID=$!
for _ in $(seq 1 50); do
  curl -sf -o /dev/null "http://127.0.0.1:$DUAL_PORT/" 2>/dev/null && break
  sleep 0.1
done
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/providers" \
  -H 'Content-Type: application/json' \
  -d "{\"name\":\"pool-relay-e\",\"api_key\":\"sk-pool-fake-e\",\"openai_base\":\"http://127.0.0.1:$DUAL_PORT/v1\"}" | grep -q '"added"' || fail_exit "32 provider e 失败"
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/provider-models" \
  -H 'Content-Type: application/json' \
  -d '{"provider":"pool-relay-e","action":"enable","model":"pool-model-a"}' >/dev/null
REV32="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/pools" | json_field revision)"
curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/pools" \
  -H 'Content-Type: application/json' \
  -d '{"expected_revision":'"$REV32"',"pools":{
    "fabric-dual":{"enabled":true,"strategy":"priority_failover","allowed_locations":["cloud"],"allow_cross_location":false,"max_attempts":3,"deadline_ms":60000,"candidates":[
      {"id":"d1","priority":1,"kind":"cloud","provider":"pool-relay-e","model_id":"pool-model-a"}]}}}' >/dev/null
# 32a /pool 路径转发命中 + 记账原 model 名（hardcoded-agent-model 未声明于
# 任何路由——只有 /pool/dual 路径能把它送进池）
CODE32="$(curl -s -o "$T/pool32" -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/pool/dual/v1/chat/completions" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"hardcoded-agent-model","messages":[{"role":"user","content":"hi"}]}')"
expect_eq "$CODE32" "200" "32a /pool 路径入口应 200"
grep -q "atlasfabric-e2e-ok" "$T/pool32" || fail_exit "32a /pool 转发响应异常"
ROW32="$(curl -sf "http://127.0.0.1:$GW_PORT/api/requests?limit=1" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const r=JSON.parse(s).requests[0];console.log([r.route,r.model,r.upstream,r.status].join(' '))})")"
# S4 记账契约（块7 O1 安全评审收口）：route 列 = 固定路由模板（不带实际
# 池名——未鉴权/畸形请求不落客户端可控路径）；model 列 = 可信物理目标
#（final_target 同维，云候选 = provider/model_id）；原请求 model 名只作
# 净化展示字段进 pool_summary.requested_model
expect_eq "$ROW32" "/pool/{name}/v1/chat/completions pool-relay-e/pool-model-a pool:d1 200" "32a 记账缺项（route 模板/可信物理目标/upstream）"
# 32b 池过滤模型视图：该池当前可服务候选投影
MODELS32="$(curl -s -o "$T/models32" -w '%{http_code}' -H "$AUTH" "http://127.0.0.1:$GW_PORT/pool/dual/v1/models")"
expect_eq "$MODELS32" "200" "32b 池模型视图应 200"
node -e "const j=JSON.parse(require('fs').readFileSync('$T/models32','utf8'));if(j.object!=='list'||!j.data.some(e=>e.id==='pool-model-a'&&e.sources.includes('cloud')))process.exit(1)" || fail_exit "32b 池模型视图缺 pool-model-a"
# 32c 未知池 → 与 fabric-<未知> 同形 400 unknown_pool
CODE32C="$(curl -s -o "$T/pool32c" -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/pool/nope/v1/chat/completions" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"whatever","messages":[]}')"
expect_eq "$CODE32C" "400" "32c 未知池应 400"
node -e "const j=JSON.parse(require('fs').readFileSync('$T/pool32c','utf8'));if(j.status!=='unknown_pool')process.exit(1)" || fail_exit "32c 错误体缺 unknown_pool"
kill "$STUB_DUAL_PID" 2>/dev/null || true
wait "$STUB_DUAL_PID" 2>/dev/null || true
pass "32 池同端口双入口（/pool 转发命中 + 记账固定模板/可信物理目标 + 池过滤模型视图 + unknown_pool 400）"

# ── 块8 O2 S2 无状态 /v1/responses 入站适配（0.1.19：步 33）──
