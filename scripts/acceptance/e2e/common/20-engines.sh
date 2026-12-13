# 10. 占用/重入复验（语义裁定：同 root 重入 = 锁 busy exit 4；异 root 同口 = 端口冲突 exit 3；都不改号）
set +e
"$T/prefix/bin/atlasfabric" start --port $GW_PORT --root "$GW_ROOT" >/dev/null 2>&1
RC_SAME=$?
TMP_ROOT2="$T/other-root"
"$T/prefix/bin/atlasfabric" start --port $GW_PORT --root "$TMP_ROOT2" >/dev/null 2>&1
RC_OTHER=$?
set -e
expect_eq "$RC_SAME" "4" "同 root 重入期望 exit 4"
expect_eq "$RC_OTHER" "3" "异 root 同口期望 exit 3"
pass "10 重入 exit 4 / 端口冲突 exit 3"

# ── ③-2 引擎生命周期（Task 7 扩展：步 11-14） ──
ENG1_PORT=9187
ENG2_PORT=9188
ENG3_PORT=9189
pkill -f "stub-engine.py" 2>/dev/null || true
sleep 0.3

# 11. 引擎配置 + start/stop 生命周期（AF 自有账本）
ENGINES_PUT="$(curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/engines" \
  -H 'Content-Type: application/json' \
  -d '{"expected_revision":0,"engines":{"e1":{"type":"vllm","models":["engine-model-1"],"port":'"$ENG1_PORT"',"gpu_role":"exclusive","launch":{"argv":["python3","'"$SCRIPT_DIR"'/stub-engine.py","--port","'"$ENG1_PORT"'","--mode","healthy"]},"ready_timeout":10,"sleep":{"enabled":true}},"e2":{"type":"vllm","models":["engine-model-2"],"port":'"$ENG2_PORT"',"gpu_role":"exclusive","launch":{"argv":["python3","'"$SCRIPT_DIR"'/stub-engine.py","--port","'"$ENG2_PORT"'","--mode","healthy"]},"ready_timeout":10}}}')"
echo "$ENGINES_PUT" | grep -q '"revision": 1\|"revision":1' || fail_exit "engines PUT 异常: $ENGINES_PUT"
START1="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/engines/e1/start")"
echo "$START1" | grep -q '"status": "started"\|"status":"started"' || fail_exit "e1 start 异常: $START1"
OWN="$(curl -sf "http://127.0.0.1:$GW_PORT/api/engines" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>console.log(JSON.parse(s).engines.e1.ownership))")"
expect_eq "$OWN" "owned" "e1 启动后归属"
STOP1="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/engines/e1/stop")"
echo "$STOP1" | grep -q '"status": "stopped"\|"status":"stopped"' || fail_exit "e1 stop 异常: $STOP1"
pass "11 引擎配置 + start/stop"

# 12. 引擎推理路由：owned → 引擎直连；stopped → 503 engine_unavailable
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/engines/e1/start" >/dev/null
ENG_RESP="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"engine-model-1","messages":[{"role":"user","content":"hi"}]}')"
echo "$ENG_RESP" | grep -q "atlasfabric-e2e-engine-ok" || fail_exit "引擎路由响应异常: $ENG_RESP"
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/engines/e1/stop" >/dev/null
CODE_ENG503="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"engine-model-1","messages":[]}')"
expect_eq "$CODE_ENG503" "503" "停止引擎推理期望 503"
curl -s -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"engine-model-1","messages":[]}' | grep -q "engine_unavailable" || fail_exit "503 体缺 engine_unavailable"
pass "12 引擎推理路由 + 停止 503"

# 13. switch（exclusive 换血）+ Switch Guard（切换中非目标模型 503 + Retry-After）
SW2="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/engines/switch" \
  -H 'Content-Type: application/json' -d '{"target":"e2"}')"
echo "$SW2" | grep -q '"status": "started"\|"status":"started"' || fail_exit "switch→e2 异常: $SW2"
OWN1="$(curl -sf "http://127.0.0.1:$GW_PORT/api/engines" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>console.log(JSON.parse(s).engines.e1.ownership))")"
OWN2="$(curl -sf "http://127.0.0.1:$GW_PORT/api/engines" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>console.log(JSON.parse(s).engines.e2.ownership))")"
expect_eq "$OWN1" "stopped" "switch 后 e1"
expect_eq "$OWN2" "owned" "switch 后 e2"
GPU_MODE="$(curl -sf "http://127.0.0.1:$GW_PORT/api/gpu" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>console.log(JSON.parse(s).mode))")"
expect_eq "$GPU_MODE" "exclusive" "switch 后 GPU 模式"
# Guard 注入：向永不监听的 e3 发起 switch（后台），期间 e2 的模型请求 → 503 switching
curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/engines" \
  -H 'Content-Type: application/json' \
  -d '{"expected_revision":1,"engines":{"e1":{"type":"vllm","models":["engine-model-1"],"port":'"$ENG1_PORT"',"gpu_role":"exclusive","launch":{"argv":["python3","'"$SCRIPT_DIR"'/stub-engine.py","--port","'"$ENG1_PORT"'","--mode","healthy"]},"ready_timeout":10,"sleep":{"enabled":true}},"e2":{"type":"vllm","models":["engine-model-2"],"port":'"$ENG2_PORT"',"gpu_role":"exclusive","launch":{"argv":["python3","'"$SCRIPT_DIR"'/stub-engine.py","--port","'"$ENG2_PORT"'","--mode","healthy"]},"ready_timeout":10},"e3":{"type":"vllm","models":["engine-model-3"],"port":'"$ENG3_PORT"',"gpu_role":"exclusive","launch":{"argv":["python3","'"$SCRIPT_DIR"'/stub-engine.py","--port","'"$ENG3_PORT"'","--mode","hang"]},"ready_timeout":3}}}' >/dev/null
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/engines/switch" -H 'Content-Type: application/json' -d '{"target":"e1"}' >/dev/null
set +e
curl -s -o /dev/null --max-time 15 -X POST "http://127.0.0.1:$GW_PORT/admin/engines/switch" \
  -H 'Content-Type: application/json' -d '{"target":"e3"}' &
SW_BG_PID=$!
sleep 1
GUARD_CODE="$(curl -s -o "$T/guard_body" -D "$T/guard_hdr" -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"engine-model-2","messages":[]}')"
set -e
wait "$SW_BG_PID" 2>/dev/null || true
expect_eq "$GUARD_CODE" "503" "切换中非目标模型期望 503"
grep -qi '^retry-after: 30' $T/guard_hdr || fail_exit "503 缺 Retry-After: 30（头：$(head -3 $T/guard_hdr | tr '\n' ' ')）"
grep -q "switching" "$T/guard_body" || fail_exit "503 体缺 switching"
SW_IDLE="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/engines/switch" -H 'Content-Type: application/json' -d '{"target":"idle"}')"
echo "$SW_IDLE" | grep -q '"status": "idle"\|"status":"idle"' || fail_exit "switch→idle 异常: $SW_IDLE"
GPU_IDLE="$(curl -sf "http://127.0.0.1:$GW_PORT/api/gpu" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>console.log(JSON.parse(s).mode))")"
expect_eq "$GPU_IDLE" "idle" "idle 逃生后 GPU 模式"
pass "13 switch 换血 + Switch Guard 503/Retry-After + idle 逃生"

# 14. 外部持有引擎零信号（foreign 只读 + 409/503）+ ops（reconcile/reset）
python3 "$SCRIPT_DIR/stub-engine.py" --port $ENG1_PORT --mode healthy &
EXT_PID=$!
for _ in $(seq 1 50); do
  curl -sf -o /dev/null "http://127.0.0.1:$ENG1_PORT/health" 2>/dev/null && break
  sleep 0.1
done
CODE_FOREIGN_START="$(curl -s -o "$T/foreign_body" -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/admin/engines/e1/start")"
expect_eq "$CODE_FOREIGN_START" "409" "外部持有端口 start 期望 409"
grep -q "engine_port_foreign" "$T/foreign_body" || fail_exit "409 体缺 engine_port_foreign"
CODE_FOREIGN_INF="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"engine-model-1","messages":[]}')"
expect_eq "$CODE_FOREIGN_INF" "503" "外部持有引擎推理期望 503"
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/engines/e2/start" >/dev/null
REC="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/ops/reconcile")"
echo "$REC" | grep -q "actions" || fail_exit "reconcile 异常: $REC"
RESET="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/ops/reset")"
echo "$RESET" | grep -q "e2" || fail_exit "reset 未停 e2: $RESET"
GPU_FINAL="$(curl -sf "http://127.0.0.1:$GW_PORT/api/gpu" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>console.log(JSON.parse(s).mode))")"
expect_eq "$GPU_FINAL" "idle" "reset 后 GPU 模式"
kill "$EXT_PID" 2>/dev/null || true
rm -f "$T/guard_body" "$T/guard_hdr" "$T/foreign_body"
pass "14 foreign 零信号 + ops reconcile/reset"

# ── ③-3 观测块（Task 7 扩展：步 15-17） ──

# 15. 异常事件：先补发一次错 key 401（缓冲纯内存，步 9 重启后已清空——语义如实），
#     再断言 auth 401 warning 与未知模型 404（步 7e 为重启前，仅验证 routing 类仍在）
curl -s -o /dev/null -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H 'Authorization: Bearer sk-wrong-key' -H 'Content-Type: application/json' \
  -d '{"model":"demo-model","messages":[]}'
ANOM="$(curl -sf "http://127.0.0.1:$GW_PORT/api/anomalies?limit=100")"
ANOM_JSON="$(echo "$ANOM" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{
  const j=JSON.parse(s); const cats=new Set(j.events.map(e=>e.category));
  const auth=j.events.find(e=>e.category==='auth');
  console.log([cats.has('auth'), cats.has('routing'), auth?auth.status_code:null, auth?auth.severity:null].join(' '))})")"
expect_eq "$ANOM_JSON" "true true 401 warning" "异常事件（auth 401 warning + routing）缺项"
pass "15 异常事件 /api/anomalies（发射点 401/404）"

# 16. 指标聚合 + Prometheus 文本
MET="$(curl -sf "http://127.0.0.1:$GW_PORT/api/metrics?window=1h")"
MET_JSON="$(echo "$MET" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{
  const t=JSON.parse(s).totals; console.log([t.requests>=6, t.errors>=1].join(' '))})")"
expect_eq "$MET_JSON" "true true" "指标聚合 requests>=6 errors>=1 缺项"
PROM_HDR="$(curl -sf -D - -o /dev/null "http://127.0.0.1:$GW_PORT/metrics" | grep -i '^content-type:')"
echo "$PROM_HDR" | grep -qi "text/plain" || fail_exit "/metrics 内容类型异常: $PROM_HDR"
PROM="$(curl -sf "http://127.0.0.1:$GW_PORT/metrics")"
echo "$PROM" | grep -q "^atlasfabric_requests_total " || fail_exit "/metrics 缺 requests_total"
echo "$PROM" | grep -q "^atlasfabric_anomalies_total{" || fail_exit "/metrics 缺 anomalies_total"
pass "16 /api/metrics 聚合 + /metrics Prometheus"

# 17. token/TTFT 落库：流式行 in=13/out=5/cached=1（SSE usage 旁路）、非流式行 in=11/cached=3/out=7。
#     两个 find 谓词互斥（tokens_in 13≠11）——命中即证明两条不同请求记录各自落行
REQLOG2="$(curl -sf "http://127.0.0.1:$GW_PORT/api/requests?limit=50")"
TOK_JSON="$(echo "$REQLOG2" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{
  const rows=JSON.parse(s).requests;
  const stream=rows.find(r=>r.tokens_in===13 && r.tokens_out===5 && r.tokens_in_cached===1 && r.ttft_ms!=null);
  const nonstream=rows.find(r=>r.tokens_in===11 && r.tokens_in_cached===3 && r.tokens_out===7);
  console.log([!!stream, !!nonstream].join(' '))})")"
expect_eq "$TOK_JSON" "true true" "token 落库缺项（流式 13/5/1+ttft / 非流式 11/3/7，谓词互斥保证两行）"
pass "17 token/TTFT 采集落库（SSE 旁路 + 非流式解析，双路径区分）"

# ── ③-4 云端块（0.1.5 P1：步 18-20） ──

