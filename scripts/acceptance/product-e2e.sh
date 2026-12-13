#!/usr/bin/env bash
# 产品候选包 e2e 验收 harness（实施计划 Task 7；Task 8 Ubuntu 复用同一脚本）。
# 用法：bash scripts/acceptance/product-e2e.sh [tgz路径]
# 缺省取 .product-cache/atlaswork-atlasfabric-0.1.5.tgz。
# 全程隔离：mktemp 临时 HOME/prefix/root，端口 9185（网关）/9186（桩上游）。
# 哨兵：IFF_STATE_DIR/MACFABRIC_STATE_DIR 导出但断言不落盘（旧环境变量不参与）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
# 块6 T3（F-4①）：缺省 TGZ 版本随 packages/product/package.json 动态取——不再钉死旧版本。
TGZ="${1:-$ROOT_DIR/.product-cache/atlaswork-atlasfabric-$(node -p "require('$ROOT_DIR/packages/product/package.json').version").tgz}"
GW_PORT=9185
STUB_PORT=9186
PF_PORT=9190   # 块4 步 30：池首选桩（模式可注入）
FO_PORT=9191   # 块4 步 30：池次选桩
DUAL_PORT=9192 # 块7 O1 步 32：/pool 路径入口桩（S4 双入口冒烟）
RL_PORT=9193   # 块10 O4 步 35：限流响应头桩（ratelimit 模式）
GW_ROOT=""   # trap 里要用，启动后填
STUB_PID=""
RL_PID=""        # 步 35：限流头桩 PID
OAUTH_STUB_PID="" # 步 35：合成 OAuth 端点桩 PID
OAUTH_PORT=""    # 步 35：合成 OAuth 桩实际端口（随机端口 stdout 取）

pass() { echo "PASS: $*"; }
fail_exit() { echo "FAIL: $*" >&2; exit 1; }
expect_eq() { [ "$1" = "$2" ] || fail_exit "$3（期望 [$2] 实得 [$1]）"; }

sha256_file() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

json_field() { # json_field <field> —— stdin JSON
  node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log(j[process.argv[1]])})" "$1"
}

# 0.1.9 配置分层：profiles/bindings 走 admin API（明文密钥不经 HTTP），secrets 由脚本直接落盘
af_put() { # af_put <profiles|bindings> <bodyfile> —— PUT 配置分片（整份替换）
  curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/$1" -H 'Content-Type: application/json' -d @"$2" >/dev/null
}
seed_secret() { # seed_secret <id> <value> —— secrets/upstreams/<id>（0600，与迁移/导入写路径同语义）
  mkdir -p "$GW_ROOT/secrets/upstreams"
  printf '%s' "$2" > "$GW_ROOT/secrets/upstreams/$1"
  chmod 600 "$GW_ROOT/secrets/upstreams/$1"
}

[ -f "$TGZ" ] || fail_exit "tarball 不存在: $TGZ"

T="$(mktemp -d)"
trap 'kill "$STUB_PID" "$RL_PID" "$OAUTH_STUB_PID" 2>/dev/null || true
      if [ -n "$GW_ROOT" ]; then "$T/prefix/bin/atlasfabric" stop --root "$GW_ROOT" >/dev/null 2>&1 || true; fi
      # 兜底：按临时 root 特征清理残留网关/桩进程（不影响任何其他实例）
      pkill -f "atlasfabric_gateway --root $GW_ROOT" 2>/dev/null || true
      pkill -f "stub-upstream.py --port $STUB_PORT" 2>/dev/null || true
      pkill -f "stub-upstream.py --port $PF_PORT" 2>/dev/null || true
      pkill -f "stub-upstream.py --port $FO_PORT" 2>/dev/null || true
      pkill -f "stub-upstream.py --port $DUAL_PORT" 2>/dev/null || true
      # 包引擎子进程为 -m 形态（packs_catalog launch_argv）；按本次临时 home
      # 作用域清理（不误伤宿主其他网关实例）
      pkill -f "$T/home.*atlasfabric_gateway._stub_engine" 2>/dev/null || true
      if command -v docker >/dev/null 2>&1; then
        docker rm -f af-llm.stub-docker >/dev/null 2>&1 || true
        docker rmi -f af-synthetic/stub-engine:0.1.20 >/dev/null 2>&1 || true
      fi
      rm -rf "$T"' EXIT

echo "== e2e root: $T"
echo "== tarball: $TGZ"

# 1. SHA256 与装配输出一致（清单由 build-product.mjs 落盘：<tgz>.sha256）
EXPECT_SHA="$(cut -d' ' -f1 "$TGZ.sha256" 2>/dev/null || true)"
[ -n "$EXPECT_SHA" ] || fail_exit "缺 SHA256 清单: $TGZ.sha256（先跑 node scripts/build-product.mjs）"
SHA="$(sha256_file "$TGZ")"
expect_eq "$SHA" "$EXPECT_SHA" "tarball SHA256 不匹配"
pass "1 tarball sha256"

# 2. 隔离安装（临时 HOME + 临时 npm prefix；装不上即 FAIL）
export HOME="$T/home"
export npm_config_prefix="$T/prefix"
mkdir -p "$HOME"
npm install -g --no-audit --no-fund --offline "$TGZ" >/dev/null 2>&1 \
  || fail_exit "npm install -g 失败"
[ -x "$T/prefix/bin/atlasfabric" ] || fail_exit "安装后缺 atlasfabric 可执行"
pass "2 npm install -g"

# 3. 任意 CWD 启动（哨兵 env 先导出）
export IFF_STATE_DIR="$T/iff-sentinel"
export MACFABRIC_STATE_DIR="$T/macfab-sentinel"
export IFF_DATA_DIR="$T/iff-data-sentinel"
GW_ROOT="$T/home/.atlasfabric"
cd "$T"
START_JSON="$("$T/prefix/bin/atlasfabric" start --port $GW_PORT --root "$GW_ROOT")"
echo "$START_JSON" | grep -q "console_url" || fail_exit "start 未输出 console_url: $START_JSON"
curl -sf "http://127.0.0.1:$GW_PORT/healthz" | grep -q '"ok": true' || fail_exit "/healthz 非 200 ok"
curl -sf "http://127.0.0.1:$GW_PORT/" | grep -q 'id="root"' || fail_exit "GET / 未伺服单文件控制台（console_url 空头支票）"
pass "3 start + healthz + 控制台伺服（含运行时首启解包）"

# 4. 哨兵：旧系统环境变量不得落盘
[ ! -e "$T/iff-sentinel" ] || fail_exit "IFF_STATE_DIR 被使用（哨兵目录被创建）"
[ ! -e "$T/macfab-sentinel" ] || fail_exit "MACFABRIC_STATE_DIR 被使用"
[ ! -e "$T/iff-data-sentinel" ] || fail_exit "IFF_DATA_DIR 被使用"
[ -d "$GW_ROOT" ] || fail_exit "网关未使用指定 root"
pass "4 旧环境变量哨兵未触发"

# 5. 桩上游
python3 "$SCRIPT_DIR/stub-upstream.py" --port $STUB_PORT &
STUB_PID=$!
for _ in $(seq 1 50); do
  if curl -sf -o /dev/null "http://127.0.0.1:$STUB_PORT" 2>/dev/null; then break; fi
  sleep 0.1
done
pass "5 stub upstream :$STUB_PORT"

# 6. 配置：上游（profiles+bindings+secrets 分层）+ 访问密钥（全部合成哑值）
seed_secret u1 'sk-stub-upstream-key'
UP_REV="$(curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/profiles" \
  -H 'Content-Type: application/json' \
  -d '{"expected_revision":0,"profiles":{"u1":{"kind":"cloud","models":["demo-model"],"credential_ref":"upstreams/u1","ingress":{"openai":true,"anthropic":true},"enabled":true,"source":"user","note":"e2e"}}}' \
  | json_field revision)"
BIND_REV="$(curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/bindings" \
  -H 'Content-Type: application/json' \
  -d '{"expected_revision":0,"bindings":{"u1":{"openai_base_url":"http://127.0.0.1:'"$STUB_PORT"'","host_scope":"this-host"}}}' \
  | json_field revision)"
KEY_REV="$(curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/keys" \
  -H 'Content-Type: application/json' \
  -d '{"expected_revision":0,"keys":[{"id":"e2e","key":"sk-e2e-local-0000000000000000"}]}' \
  | json_field revision)"
expect_eq "$UP_REV" "1" "profiles PUT revision"
expect_eq "$BIND_REV" "1" "bindings PUT revision"
expect_eq "$KEY_REV" "1" "密钥 PUT revision"
pass "6 admin PUT profiles/bindings/keys"

AUTH="Authorization: Bearer sk-e2e-local-0000000000000000"

# 7. agent 请求五连
NONSTREAM="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"demo-model","messages":[{"role":"user","content":"hi"}]}')"
echo "$NONSTREAM" | grep -q "atlasfabric-e2e-ok" || fail_exit "非流式响应缺标记"
pass "7a 非流式 chat"

STREAM="$(curl -sf -N --max-time 10 -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"demo-model","stream":true,"messages":[{"role":"user","content":"hi"}]}')"
echo "$STREAM" | grep -q '\[DONE\]' || fail_exit "流式未收满 [DONE]"
[ "$(echo "$STREAM" | grep -c '^data:')" -ge 4 ] || fail_exit "流式块数不足"
pass "7b 流式 SSE"

MSGS="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/v1/messages" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"demo-model","messages":[{"role":"user","content":"hi"}]}')"
# 0.1.6 桥后 /v1/messages 默认转换（u1 未声明 native）→ 上游 OpenAI 响应转 Anthropic 形
echo "$MSGS" | grep -q "atlasfabric-e2e-ok" || fail_exit "anthropic 路由异常（桥转换缺标记）"
pass "7c /v1/messages（0.1.6 桥转换）"

CODE_401="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H 'Authorization: Bearer sk-wrong-key' -H 'Content-Type: application/json' \
  -d '{"model":"demo-model","messages":[]}')"
expect_eq "$CODE_401" "401" "错 key 期望 401"
pass "7d 错 key 401"

CODE_404="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"no-such-model","messages":[]}')"
expect_eq "$CODE_404" "404" "未知模型期望 404"
pass "7e 未知模型 404"

# 8. 请求日志：rows ≥ 5、无 body 字段
REQLOG="$(curl -sf "http://127.0.0.1:$GW_PORT/api/requests?limit=50")"
ROWS="$(echo "$REQLOG" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>console.log(JSON.parse(s).requests.length))")"
[ "$ROWS" -ge 5 ] || fail_exit "请求日志行数 $ROWS < 5"
echo "$REQLOG" | grep -q '"body"' && fail_exit "请求日志泄漏 body 字段"
pass "8 请求日志 rows=$ROWS 无 body"

# 9. 停止 → stopped → 重启同根同口 → 配置持久化
"$T/prefix/bin/atlasfabric" stop --root "$GW_ROOT" >/dev/null
STATUS_1="$("$T/prefix/bin/atlasfabric" status --root "$GW_ROOT")"
expect_eq "$STATUS_1" "stopped" "stop 后 status"
"$T/prefix/bin/atlasfabric" start --port $GW_PORT --root "$GW_ROOT" >/dev/null
REV_AFTER="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/profiles" | json_field revision)"
expect_eq "$REV_AFTER" "$UP_REV" "重启后 revision 持久化"
pass "9 stop/restart 持久化"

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

# 18. 预设面 + 双路径加 provider + secret 0600 + 响应零泄漏
PRESets_LEN="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/cloud/presets" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);const ds=j.presets.find(p=>p.id==='deepseek');console.log([j.presets.length, ds?ds.env_var:null].join(' '))})")"
expect_eq "$PRESets_LEN" "9 ATLASFABRIC_DEEPSEEK_KEY" "预设面（9 预设 + AF env 命名）缺项"
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/providers" \
  -H 'Content-Type: application/json' -d '{"preset":"deepseek","api_key":"sk-cloud-fake-1"}' \
  | grep -q '"added"' || fail_exit "preset 加 provider 失败"
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/providers" \
  -H 'Content-Type: application/json' \
  -d "{\"name\":\"relay-e2e\",\"api_key\":\"sk-cloud-fake-2\",\"openai_base\":\"http://127.0.0.1:$STUB_PORT/v1\"}" \
  | grep -q '"added"' || fail_exit "manual 加 provider 失败"
CLOUD_VIEW="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/cloud/providers")"
echo "$CLOUD_VIEW" | grep -q "sk-cloud-fake" && fail_exit "GET providers 泄漏明文 key"
CLOUD_JSON="$(echo "$CLOUD_VIEW" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{
  const j=JSON.parse(s);const p=j.providers.find(x=>x.name==='relay-e2e');
  console.log([p?p.key_source:null, p?(p.config_fingerprint||'').length:0].join(' '))})")"
expect_eq "$CLOUD_JSON" "managed 16" "provider 视图（key_source=managed + 16 位指纹）缺项"
SEC_MODE="$(node -e "const fs=require('fs');console.log(fs.statSync(process.argv[1]).mode & 0o777)" "$GW_ROOT/secrets/cloud_secrets.env")"
expect_eq "$SEC_MODE" "384" "cloud_secrets.env 权限非 0600"
pass "18 云端预设 + 双路径加 provider + secret 0600 + 零泄漏"

# 19. 第三路由类 engine→upstream→cloud：云路由命中 / upstream 优先 / 移除后回落云
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/provider-models" \
  -H 'Content-Type: application/json' \
  -d '{"provider":"relay-e2e","action":"enable","model":"cloud-model-1"}' \
  | grep -q '"routable_count": 1' || fail_exit "enable 模型失败"
CODE_CLOUD="$(curl -s -o "$T/cloud_body" -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H 'Authorization: Bearer sk-e2e-local-0000000000000000' -H 'Content-Type: application/json' \
  -d '{"model":"cloud-model-1","messages":[]}')"
expect_eq "$CODE_CLOUD" "200" "云路由推理期望 200"
grep -q "atlasfabric-e2e-ok" "$T/cloud_body" || fail_exit "云路由响应体异常"
# S3e-2 契约（块11 O5 第七批 #2）：无凭据读 → 身份列（model/upstream）不透出 + requests.detail 降级标注（两态差异化 no-store）
REQ_ROW_NC="$(curl -sf "http://127.0.0.1:$GW_PORT/api/requests?limit=5" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);const r=j.requests[0];console.log([r.model===undefined&&r.upstream===undefined?'masked':'leaked',(j.restricted_sections||[]).join(',')].join(' '))})")"
expect_eq "$REQ_ROW_NC" "masked requests.detail" "无凭据 requests 身份列应降级（S3e-2）"
REQ_ROW="$(curl -sf -H "$AUTH" "http://127.0.0.1:$GW_PORT/api/requests?limit=5" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const r=JSON.parse(s).requests[0];console.log([r.model,r.upstream].join(' '))})")"
expect_eq "$REQ_ROW" "cloud-model-1 cloud:relay-e2e" "云路由记账行（upstream=cloud:relay-e2e）缺项"
# upstream 同模型双声明 → upstream 优先
curl -sf "http://127.0.0.1:$GW_PORT/admin/profiles" > "$T/prof19.json"
curl -sf "http://127.0.0.1:$GW_PORT/admin/bindings" > "$T/bnd19.json"
node -e "const fs=require('fs');const p=JSON.parse(fs.readFileSync('$T/prof19.json','utf8'));p.profiles['u-cloud']={kind:'cloud',models:['cloud-model-1'],credential_ref:'upstreams/u-cloud',ingress:{openai:true,anthropic:true},enabled:true,source:'user',note:'e2e'};fs.writeFileSync('$T/prof19put.json',JSON.stringify({expected_revision:p.revision,profiles:p.profiles}));const b=JSON.parse(fs.readFileSync('$T/bnd19.json','utf8'));b.bindings['u-cloud']={openai_base_url:'http://127.0.0.1:$STUB_PORT/v1',host_scope:'this-host'};fs.writeFileSync('$T/bnd19put.json',JSON.stringify({expected_revision:b.revision,bindings:b.bindings}))" || fail_exit "19 上游夹具构造失败"
af_put profiles "$T/prof19put.json"
af_put bindings "$T/bnd19put.json"
seed_secret u-cloud 'up-e2e-key'
curl -s -o /dev/null -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H 'Authorization: Bearer sk-e2e-local-0000000000000000' -H 'Content-Type: application/json' \
  -d '{"model":"cloud-model-1","messages":[]}'
REQ_ROW2="$(curl -sf -H "$AUTH" "http://127.0.0.1:$GW_PORT/api/requests?limit=3" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).requests[0].upstream)})")"
expect_eq "$REQ_ROW2" "u-cloud" "upstream 应优先于云路由"
# 移除 upstream → 回落云路由（块1 F1b 契约：删 profile 前须先摘 binding——
# 0.1.10 后首跑全量 e2e 补齐该迁移；先 bindings 后 profiles）
curl -sf "http://127.0.0.1:$GW_PORT/admin/profiles" > "$T/prof19b.json"
curl -sf "http://127.0.0.1:$GW_PORT/admin/bindings" > "$T/bnd19b.json"
node -e "const fs=require('fs');const p=JSON.parse(fs.readFileSync('$T/prof19b.json','utf8'));delete p.profiles['u-cloud'];fs.writeFileSync('$T/prof19bput.json',JSON.stringify({expected_revision:p.revision,profiles:p.profiles}));const b=JSON.parse(fs.readFileSync('$T/bnd19b.json','utf8'));delete b.bindings['u-cloud'];fs.writeFileSync('$T/bnd19bput.json',JSON.stringify({expected_revision:b.revision,bindings:b.bindings}))" || fail_exit "19 上游移除夹具构造失败"
af_put bindings "$T/bnd19bput.json"
af_put profiles "$T/prof19bput.json"
rm -f "$GW_ROOT/secrets/upstreams/u-cloud"
curl -s -o /dev/null -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H 'Authorization: Bearer sk-e2e-local-0000000000000000' -H 'Content-Type: application/json' \
  -d '{"model":"cloud-model-1","messages":[]}'
REQ_ROW3="$(curl -sf -H "$AUTH" "http://127.0.0.1:$GW_PORT/api/requests?limit=3" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).requests[0].upstream)})")"
expect_eq "$REQ_ROW3" "cloud:relay-e2e" "upstream 移除后应回落云路由"
pass "19 第三路由类（云命中 / upstream 优先 / 回落）"

# 20. 管理闭环：别名解析（记账原名）/ discover / provider-test / 删除后 404
# 指纹取现值（enable 改过记录，步 18 的视图已过期）
FP="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/cloud/providers" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).providers.find(x=>x.name==='relay-e2e').config_fingerprint)})")"
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/provider-alias" \
  -H 'Content-Type: application/json' \
  -d "{\"provider\":\"relay-e2e\",\"model_id\":\"cloud-model-1\",\"alias\":\"cm1\",\"expected_config_fingerprint\":\"$FP\"}" \
  | grep -q '"updated"' || fail_exit "设别名失败"
curl -s -o /dev/null -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H 'Authorization: Bearer sk-e2e-local-0000000000000000' -H 'Content-Type: application/json' \
  -d '{"model":"cm1","messages":[]}'
ALIAS_ROW="$(curl -sf -H "$AUTH" "http://127.0.0.1:$GW_PORT/api/requests?limit=3" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const r=JSON.parse(s).requests[0];console.log([r.model,r.upstream].join(' '))})")"
expect_eq "$ALIAS_ROW" "cm1 cloud:relay-e2e" "别名路由（记账用原名 cm1）缺项"
DISC="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/discover" -H 'Content-Type: application/json' -d '{"provider":"relay-e2e"}' | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);const row=j.models.find(m=>m.id==='discovered-e2e-model');console.log([j.status,typeof j.cloud_models,row&&row.provider==='relay-e2e'].join(' '))})")"
expect_eq "$DISC" "ok number true" "discover（provider 过滤 + cloud_models 计数 + 行 id/provider）缺项"
PT="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/cloud/provider-test" -H 'Content-Type: application/json' -d '{"provider":"relay-e2e"}' | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log([j.key_set,j.ok].join(' '))})")"
expect_eq "$PT" "true true" "provider-test（key 在管 + 探针过）缺项"
curl -sf -X DELETE "http://127.0.0.1:$GW_PORT/admin/cloud/providers" \
  -H 'Content-Type: application/json' -d '{"name":"relay-e2e"}' | grep -q '"deleted"' || fail_exit "删除 provider 失败"
CODE_GONE="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H 'Authorization: Bearer sk-e2e-local-0000000000000000' -H 'Content-Type: application/json' \
  -d '{"model":"cloud-model-1","messages":[]}')"
expect_eq "$CODE_GONE" "404" "删除后云模型应 404 no_route（不静默 fallback）"
pass "20 管理闭环（别名/discover/provider-test/删除即 404）"

# 21. 安全深化（0.1.5 P2）：初态 → off 放行 → enable 首把一次性 → create/revoke → 过期拒 → 审计列
SEC0="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/security/status" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log([j.active,String(j.policy),j.enforced,j.key_count,j.effective_keys].join(' '))})")"
expect_eq "$SEC0" "false null true 1 1" "security 初态缺项（终审 I-D：null≡all fail-closed，enforced=真；effective_keys=数据面有效数）"
EN_OFF="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/security/enable" \
  -H 'Content-Type: application/json' -d '{"enforce":false}' \
  | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).policy)})")"
expect_eq "$EN_OFF" "off" "enable off 失败"
CODE_OFF="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H 'Content-Type: application/json' \
  -d '{"model":"demo-model","messages":[]}')"
expect_eq "$CODE_OFF" "200" "policy off 应放行无凭证请求"
EN2="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/security/enable" \
  -H 'Content-Type: application/json' -d '{"enforce":true}' \
  | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log([j.policy,String(j.key)].join(' '))})")"
expect_eq "$EN2" "all null" "复 enable（有 key）不应发新把"
CREATED="$(curl -sf -D "$T/sec_hdr" -X POST "http://127.0.0.1:$GW_PORT/admin/security/keys" \
  -H 'Content-Type: application/json' -d '{"name":"e2e-ops"}')"
GEN_KEY="$(echo "$CREATED" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).key)})")"
echo "$GEN_KEY" | grep -q "^sk-af-" || fail_exit "生成 key 前缀异常"
grep -qi "no-store" "$T/sec_hdr" || fail_exit "create 响应缺 Cache-Control: no-store"
STATUS_NOLEAK="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/security/status" | grep -c "sk-af-" || true)"
expect_eq "$STATUS_NOLEAK" "0" "status 明文泄漏"
CODE_GEN="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H "Authorization: Bearer $GEN_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"demo-model","messages":[]}')"
expect_eq "$CODE_GEN" "200" "生成 key 应可推理"
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/security/keys/revoke" \
  -H 'Content-Type: application/json' -d '{"id":"e2e"}' | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).status)})" | grep -qx ok || fail_exit "revoke 失败"
RR="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/admin/security/keys/revoke" \
  -H 'Content-Type: application/json' -d '{"id":"e2e"}')"
expect_eq "$RR" "404" "重复 revoke 应 404"
# 审计列：最近一行的 key_name 应为生成 key 的名（e2e-ops 之前的生成行）或 401 行 null
# （S3e-2 起 /api/requests 身份列须凭据读——须在过期 key 整份替换 PUT 清库前取）
KN="$(curl -sf -H "Authorization: Bearer $GEN_KEY" "http://127.0.0.1:$GW_PORT/api/requests?limit=10" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const rows=JSON.parse(s).requests;const ok=rows.find(r=>r.status===200&&r.route.includes('chat'));console.log(ok?key_name_of(ok):'none');function key_name_of(r){return r.key_name}})")"
expect_eq "$KN" "e2e-ops" "审计列 key_name 缺项"
# 过期 key fail-closed：PUT 带 expires 过去时间 → 401（整份替换清库，须在审计列读取之后）
KEYREV="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/keys" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).revision)})")"
PAST="$(node -e "console.log(new Date(Date.now()-86400000).toISOString())")"
curl -s -o /dev/null -X PUT "http://127.0.0.1:$GW_PORT/admin/keys" -H 'Content-Type: application/json' \
  -d "{\"expected_revision\":$KEYREV,\"keys\":[{\"id\":\"t2\",\"key\":\"sk-exp-test\",\"expires_at\":\"$PAST\"}]}"
CODE_EXP="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H "Authorization: Bearer sk-exp-test" -H 'Content-Type: application/json' \
  -d '{"model":"demo-model","messages":[]}')"
expect_eq "$CODE_EXP" "401" "过期 key 应 401"
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/security/enable" \
  -H 'Content-Type: application/json' -d '{"enforce":false}' >/dev/null  # 还原 off，避免影响后续步骤
pass "21 安全深化（初态/off 放行/首把一次性/revoke/过期拒/审计列）"

# 22. 能力包（0.1.5 P3）：目录 → 安装（桥写 engines.json）→ 引擎启动 → 数据面 → 卸载序列 → 重装 → 收尾
PACKS_JQ() { node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log(($1)(j))})"; }
# 块9 O3 S5：目录增三个容器条目（stub-docker/ninfer=linux、darwin-stub=darwin）；
# 块11 O5 S1：增两 darwin 原生进程形态合成占位（mlx-synth/llama-cpp-metal-synth，实装归 M1）。
# 列表面全集可见（平台门禁在安装面 409，不隐藏条目）——按 pack_id 集合断言
# （宿主无关），首条仍为 stub-echo（对齐 CI 首跑「目录缺项」过期期望）。
CAT_SET="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/packs/catalog" | PACKS_JQ "j=>j.packs.map(p=>p.pack_id).sort().join(' ')")"
expect_eq "$CAT_SET" "llm.darwin-stub llm.llama-cpp-metal-synth llm.mlx-synth llm.ninfer llm.stub-docker llm.stub-echo" "目录条目集缺项"
CAT_0="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/packs/catalog" | PACKS_JQ "j=>[j.packs[0].pack_id,j.packs[0].manifest.model.id].join(' ')")"
expect_eq "$CAT_0" "llm.stub-echo stub-pack-model" "目录首条缺项"
POL0="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/packs/policy" | PACKS_JQ "j=>[j.max_model_parameters_b,j.system_reserved_memory_mb].join(' ')")"
expect_eq "$POL0" "4 8192" "策略默认缺项"
INST="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/packs/install" -H 'Content-Type: application/json' \
  -d '{"pack_id":"llm.stub-echo"}' | PACKS_JQ "j=>[j.pack_id,j.status].join(' ')")"
expect_eq "$INST" "llm.stub-echo preflight" "安装受理缺项"
STAGE=""
for _ in $(seq 1 60); do
  STAGE="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/packs/status" | PACKS_JQ "j=>{const r=j.packs.find(x=>x.pack_id==='llm.stub-echo');return r?r.stage:'none'}")"
  [ "$STAGE" = "installed" ] && break
  [ "$STAGE" = "failed" ] && fail_exit "安装落 failed（查 status error 行）"
  sleep 0.5
done
expect_eq "$STAGE" "installed" "安装未达 installed"
ENG="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/engines" | PACKS_JQ "j=>{const e=j.engines['llm.stub-echo'];return e?[e.type,e.models[0],e.gpu_role].join(' '):'missing'}")"
expect_eq "$ENG" "generic stub-pack-model none" "桥未写 engines.json spec"
STARTED="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/engines/llm.stub-echo/start" | PACKS_JQ "j=>j.status")"
expect_eq "$STARTED" "started" "包引擎启动失败"
CHAT_PACK="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H 'Authorization: Bearer sk-e2e-local-0000000000000000' -H 'Content-Type: application/json' \
  -d '{"model":"stub-pack-model","messages":[]}' | PACKS_JQ "j=>j.choices[0].message.content")"
expect_eq "$CHAT_PACK" "atlasfabric-pack-ok" "包引擎数据面缺项"
STOPPED="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/engines/llm.stub-echo/stop" | PACKS_JQ "j=>j.status")"
expect_eq "$STOPPED" "stopped" "包引擎停止失败"
CODE_PACK503="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H 'Authorization: Bearer sk-e2e-local-0000000000000000' -H 'Content-Type: application/json' \
  -d '{"model":"stub-pack-model","messages":[]}')"
expect_eq "$CODE_PACK503" "503" "包引擎停止后数据面应 503（终审 I-15）"
PREV="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/packs/uninstall-preview?pack_id=llm.stub-echo" | PACKS_JQ "j=>j.affected_pools.length")"
expect_eq "$PREV" "0" "卸载预览缺项"
CODE_U409="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/admin/packs/uninstall" \
  -H 'Content-Type: application/json' -d '{"pack_id":"llm.stub-echo","confirmed":false}')"
expect_eq "$CODE_U409" "409" "未确认卸载应 409（安全默认）"
REM="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/packs/uninstall" \
  -H 'Content-Type: application/json' -d '{"pack_id":"llm.stub-echo","confirmed":true}' | PACKS_JQ "j=>[j.pack_id,j.status].join(' ')")"
expect_eq "$REM" "llm.stub-echo removed" "确认卸载缺项"
ENG2="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/engines" | PACKS_JQ "j=>String('llm.stub-echo' in j.engines)")"
expect_eq "$ENG2" "false" "卸载后桥条目应消失"
CODE_RE="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/admin/packs/install" \
  -H 'Content-Type: application/json' -d '{"pack_id":"llm.stub-echo"}')"
expect_eq "$CODE_RE" "202" "removed 后应可重装"
for _ in $(seq 1 60); do
  STAGE2="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/packs/status" | PACKS_JQ "j=>{const r=j.packs.find(x=>x.pack_id==='llm.stub-echo');return r?r.stage:'none'}")"
  [ "$STAGE2" = "installed" ] && break
  sleep 0.5
done
expect_eq "$STAGE2" "installed" "重装未达 installed"
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/packs/uninstall" \
  -H 'Content-Type: application/json' -d '{"pack_id":"llm.stub-echo","confirmed":true}' >/dev/null \
  || fail_exit "收尾卸载失败"
pass "22 能力包（目录/策略/安装桥/引擎数据面/卸载序列/重装）"

# 23. 部署向导（0.1.5 P4）：options 形状（平台自适应断言）+ search 错误契约（不出网）
OSL="$(uname -s | tr '[:upper:]' '[:lower:]')"
OPT="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/deploy/options" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log([j.capabilities.length,j.engines.map(e=>e.id).join(','),j.platform.os,j.engines.every(e=>typeof e.available==='boolean'),Object.values(j.deployment_modes).every(m=>m.length===1&&m[0]==='packs-catalog')].join(' '))})")"
expect_eq "$OPT" "5 llama_cpp,vllm,sglang,docker $OSL true true" "向导 options 缺项"
SR="$(curl -s -D "$T/wiz_hdr" -o "$T/wiz_body" -w '%{http_code}' "http://127.0.0.1:$GW_PORT/admin/deploy/search")"
expect_eq "$SR" "400" "search 缺 q 应 400"
grep -qi "no-store" "$T/wiz_hdr" || fail_exit "search 响应缺 Cache-Control: no-store"
node -e "const j=JSON.parse(require('fs').readFileSync('$T/wiz_body','utf8'));if(j.code!=='invalid_request')process.exit(1)" || fail_exit "search 错误码缺项"
SR2="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$GW_PORT/admin/deploy/search?q=a..b")"
expect_eq "$SR2" "400" "search 路径穿越拒 400"
pass "23 部署向导（options 平台自适应 / search 错误契约 no-store / 不出网）"

# 24. 协议桥（0.1.6）：/v1/messages 默认桥转换 + anthropic 双端点直通
#     重建上游全集（profiles/bindings PUT 均为整份替换；此步含 u1 恢复 + u2 双端点声明）
PROF_REV24="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/profiles" | json_field revision)"
BIND_REV24="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/bindings" | json_field revision)"
curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/profiles" \
  -H 'Content-Type: application/json' \
  -d '{"expected_revision":'"$PROF_REV24"',"profiles":{"u1":{"kind":"cloud","models":["demo-model"],"credential_ref":"upstreams/u1","ingress":{"openai":true,"anthropic":true},"enabled":true,"source":"user","note":"e2e"},"u2":{"kind":"cloud","models":["native-model"],"credential_ref":"upstreams/u2","ingress":{"openai":true,"anthropic":true},"enabled":true,"source":"user","note":"e2e"}}}' >/dev/null
curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/bindings" \
  -H 'Content-Type: application/json' \
  -d '{"expected_revision":'"$BIND_REV24"',"bindings":{"u1":{"openai_base_url":"http://127.0.0.1:'"$STUB_PORT"'","host_scope":"this-host"},"u2":{"openai_base_url":"http://127.0.0.1:'"$STUB_PORT"'","anthropic_base_url":"http://127.0.0.1:'"$STUB_PORT"'","host_scope":"this-host"}}}' >/dev/null
seed_secret u2 'sk-stub-upstream-key'
# 24a 非流式：客户端 Anthropic 形 + usage 三桶恒等（prompt 11 − cached 3 = input 8）
B24="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/v1/messages" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"demo-model","max_tokens":32,"system":"bridge-e2e","messages":[{"role":"user","content":"hi"}]}')"
B24V="$(printf '%s' "$B24" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log([j.type,j.role,j.content[0].text,j.stop_reason,j.usage.input_tokens,j.usage.output_tokens,j.usage.cache_read_input_tokens].join(' '))})")"
expect_eq "$B24V" "message assistant atlasfabric-e2e-ok end_turn 8 7 3" "24a 桥非流式形状/usage 缺项"
# 24b 流式：事件序 message_start/content_block*/message_delta(usage 13/5)/message_stop
B24S="$(curl -sf -N --max-time 10 -X POST "http://127.0.0.1:$GW_PORT/v1/messages" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"demo-model","max_tokens":32,"stream":true,"messages":[{"role":"user","content":"hi"}]}')"
B24SV="$(printf '%s' "$B24S" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const ev=[];let md=null;for(const b of s.split('\n\n')){for(const line of b.split('\n')){if(line.startsWith('event: '))ev.push(line.slice(7));else if(line.startsWith('data: ')){try{const j=JSON.parse(line.slice(6));if(j.type==='message_delta')md=j}catch(e){}}}}const ok=ev.includes('message_start')&&ev.includes('message_stop')&&ev.some(n=>n.startsWith('content_block'))&&md&&md.usage&&md.usage.input_tokens===12&&md.usage.output_tokens===5&&md.usage.cache_read_input_tokens===1&&!!md.delta.stop_reason;console.log(ok?'ok':'bad')})")"
expect_eq "$B24SV" "ok" "24b 桥流式事件序/usage 缺项"
# 24c native 直通：u2 anthropic_native → verbatim msg-e2e-1（不转换）
B24N="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/v1/messages" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"native-model","max_tokens":16,"messages":[{"role":"user","content":"hi"}]}')"
B24NV="$(printf '%s' "$B24N" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log([j.id,Array.isArray(j.content)].join(' '))})")"
expect_eq "$B24NV" "msg-e2e-1 true" "24c native 直通应 verbatim 上游响应"
# 24d x-api-key 入站（0.1.7）：同一 key 仅经 x-api-key 单头 → 完整 Anthropic 信封
#     （旧版此处 401 invalid_api_key；24a Bearer 断言保留即为回归对照）
B24X="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/v1/messages" \
  -H "x-api-key: sk-e2e-local-0000000000000000" -H 'Content-Type: application/json' \
  -d '{"model":"demo-model","max_tokens":32,"system":"bridge-e2e","messages":[{"role":"user","content":"hi"}]}')"
B24XV="$(printf '%s' "$B24X" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log([j.type,j.role,j.content[0].text,j.stop_reason,j.usage.input_tokens,j.usage.output_tokens,j.usage.cache_read_input_tokens].join(' '))})")"
expect_eq "$B24XV" "message assistant atlasfabric-e2e-ok end_turn 8 7 3" "24d x-api-key 入站形状/usage 缺项"
pass "24 协议桥（非流式转换/流式事件序/native 直通/x-api-key 入站）"

# 25. 显式导入首批（0.1.6）：合成 IF 配置根 → 预览 → 确认门 → 导入 → noop
IFROOT="$T/ifroot"
mkdir -p "$IFROOT"
cat > "$IFROOT/cloud_provider.yaml" <<'YAML'
providers:
  if-relay-a:
    openai_base: https://if-relay-a.example/v1
    api_key: sk-if-synthetic-e2e-0001
    enabled_models:
      - if-model-a
      - if-model-b
    routing_default: if-model-a
  if-relay-b:
    openai_base: https://if-relay-b.example/v1
    api_key: sk-if-synthetic-e2e-0002
    enabled_models: []
    models:
      if-model-c:
        model_id: if-model-c-full
        supports_vision: true
YAML
python3 - "$IFROOT" <<'PY'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1] + "/security.db")
con.execute("CREATE TABLE api_keys (id TEXT, digest TEXT, name TEXT, models TEXT,"
            " created_at TEXT, expires_at TEXT, revoked_at TEXT)")
con.execute("INSERT INTO api_keys VALUES ('k-1','digest-e2e','e2e-key',NULL,"
            "'2026-01-01T00:00:00Z',NULL,NULL)")
con.commit()
con.close()
PY
# 25a 预览：/v1 剥离 + digest-only keys（不可迁移）+ 无冲突
P25="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/import/preview" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\"}")"
P25V="$(printf '%s' "$P25" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log([j.upstreams.length,j.upstreams[0].base_url,j.upstreams[1].models.join(','),j.keys.count,j.keys.migratable,j.conflicts.length].join(' '))})")"
expect_eq "$P25V" "2 https://if-relay-a.example if-model-c 1 false 0" "25a 预览缺项（/v1 剥离或 keys 元数据不符）"
# 25b 确认门：未确认 apply → 400 且零写入
C25="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/admin/import/apply" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\"}")"
expect_eq "$C25" "400" "未确认导入应 400"
# 25c 冲突 fail-closed：预置同名不同值 upstream → 409 且零写入（overwrite 前置门）
curl -sf "http://127.0.0.1:$GW_PORT/admin/profiles" > "$T/prof25.json"
curl -sf "http://127.0.0.1:$GW_PORT/admin/bindings" > "$T/bnd25.json"
node -e "const fs=require('fs');const p=JSON.parse(fs.readFileSync('$T/prof25.json','utf8'));p.profiles['if-relay-a']={kind:'cloud',models:['m-x'],credential_ref:'upstreams/if-relay-a',ingress:{openai:true,anthropic:true},enabled:true,source:'user',note:'e2e'};fs.writeFileSync('$T/prof25put.json',JSON.stringify({expected_revision:p.revision,profiles:p.profiles}));const b=JSON.parse(fs.readFileSync('$T/bnd25.json','utf8'));b.bindings['if-relay-a']={openai_base_url:'https://conflict.example',host_scope:'this-host'};fs.writeFileSync('$T/bnd25put.json',JSON.stringify({expected_revision:b.revision,bindings:b.bindings}))" || fail_exit "25c 冲突夹具构造失败"
af_put profiles "$T/prof25put.json"
af_put bindings "$T/bnd25put.json"
seed_secret if-relay-a 'sk-conflict'
CODE_409="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/admin/import/apply" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\",\"confirmed\":true}")"
expect_eq "$CODE_409" "409" "存在同名冲突且未 overwrite 应 409"
KEEP25="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/bindings" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log(j.bindings['if-relay-a'].openai_base_url)})")"
expect_eq "$KEEP25" "https://conflict.example" "冲突期应零写入"
# 25d 显式 overwrite → applied + upstreams 生效（api_key 迁移，IF 侧 openai_base 明文即密钥）
A25="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/import/apply" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\",\"confirmed\":true,\"overwrite\":true}")"
A25V="$(printf '%s' "$A25" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log([j.status,j.imported_upstreams.length,j.imported_upstreams.includes('if-relay-a')].join(' '))})")"
expect_eq "$A25V" "applied 2 true" "25d 导入 applied 缺项"
IN25="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/bindings" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);const u=j.bindings['if-relay-a'];console.log([!!u,u.openai_base_url].join(' '))})") $(cat "$GW_ROOT/secrets/upstreams/if-relay-a")"
expect_eq "$IN25" "true https://if-relay-a.example sk-if-synthetic-e2e-0001" "导入后 upstream 缺项"
# 25e 同源重复 → noop（无副本）
N25="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/import/apply" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\",\"confirmed\":true}" | json_field status)"
expect_eq "$N25" "noop" "同指纹重复导入应 noop"
pass "25 显式导入首批（预览 /v1 剥离/确认门/冲突 409 零写入/overwrite 写入/noop 幂等）"

# 26. 观测数据域导入（0.1.8 ④）：合成观测源 → 预览聚合 → 确认门 → 台账 → noop
#     夹具复用 $IFROOT：request_log.db（request_log 2 行 + device_power_samples 1 行）
#     + token-stats.json（1 源 1 天）——全部合成脱敏（if-model-* 为占位名）。
python3 - "$IFROOT" <<'PY'
import json, os, sqlite3, sys
root = sys.argv[1]
con = sqlite3.connect(root + "/request_log.db")
con.execute("CREATE TABLE request_log (id INTEGER PRIMARY KEY, req_id TEXT, key_name TEXT,"
            " model TEXT, status INTEGER, ttft_ms INTEGER, tokens_in INTEGER, tokens_out INTEGER,"
            " duration_ms INTEGER, route TEXT, cloud_provider TEXT, error TEXT, timestamp TEXT,"
            " ts TEXT, tokens_in_cached INTEGER)")
con.executemany(
    "INSERT INTO request_log (req_id,model,status,ttft_ms,tokens_in,tokens_out,duration_ms,"
    "route,timestamp,ts,tokens_in_cached) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
    [("r-1", "if-model-a", 200, 120, 10, 5, 30, "/v1/chat/completions",
      "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z", 2),
     ("r-2", "if-model-b", 200, 90, 8, 4, 25, "/v1/chat/completions",
      "2026-12-02T00:00:00Z", "2026-12-02T00:00:00Z", 0)])
con.execute("CREATE TABLE device_power_samples (ts TEXT, platform TEXT, accelerator TEXT,"
            " device_id TEXT, watts REAL, source TEXT)")
con.execute("INSERT INTO device_power_samples VALUES"
            " ('2026-12-01T00:00:00Z','e2e-os','gpu','gpu-0',42.5,'synthetic')")
con.commit()
con.close()
with open(os.path.join(root, "token-stats.json"), "w") as f:
    json.dump({"src-a": {"2026-12-01": {"if-model-a": {
        "prompt_tokens": 10, "prompt_tokens_cached": 2,
        "generation_tokens": 5, "requests": 1}}}}, f)
PY
# 26a 观测预览：聚合摘要（rows/models/device_rows/token 天数/密钥元数据）
P26="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/import/preview" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\",\"domain\":\"observability\"}")"
P26V="$(printf '%s' "$P26" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log([j.request_log.rows,j.request_log.models.length,j.power.device_rows,j.token_stats.days,j.security.count,j.security.migratable].join(' '))})")"
expect_eq "$P26V" "2 2 1 1 1 false" "26a 观测预览缺项（聚合/密钥元数据不符）"
# 26b 确认门：未确认 apply → 400
C26="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/admin/import/apply" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\",\"domain\":\"observability\"}")"
expect_eq "$C26" "400" "26b 未确认观测导入应 400"
# 26c confirmed → applied（metadata-only 台账）；重复 → noop
A26="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/import/apply" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\",\"domain\":\"observability\",\"confirmed\":true}")"
A26V="$(printf '%s' "$A26" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log([j.status,j.summary.rows,j.summary.device_rows].join(' '))})")"
expect_eq "$A26V" "applied 2 1" "26c 观测导入 applied 缺项"
[ -f "$GW_ROOT/data/import_observability.json" ] || fail_exit "26c 观测台账未落盘"
[ "$(ls "$GW_ROOT/data"/*.db 2>/dev/null | wc -l | tr -d ' ')" = "1" ] || fail_exit "26c 观测域不得写入原始行库（metadata-only）"
N26="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/import/apply" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\",\"domain\":\"observability\",\"confirmed\":true}" | json_field status)"
expect_eq "$N26" "noop" "26d 同指纹重复观测导入应 noop"
pass "26 观测数据域导入（聚合预览/确认门/applied 台账 metadata-only/noop 幂等）"

# 27. 已装能力包清单导入域（0.1.8 ④）：packs/state.json（installed + failed/null-ownership）
python3 - "$IFROOT" <<'PY'
import json, os, sys
root = sys.argv[1]
os.makedirs(os.path.join(root, "packs"), exist_ok=True)
state = {
    "p-stub": {"pack_id": "llm.stub-echo", "pack_version": "0.1.0", "status": "installed",
               "stage": "ready", "installed_at": "2026-12-01T00:00:00Z",
               "ownership": {"gpu_devices": [], "role": "llm"}},
    "p-demo": {"pack_id": "vl.demo-pack", "pack_version": "0.1.0", "status": "failed",
               "stage": "failed", "error": "engine spawn failed", "installed_at": None,
               "ownership": None},
}
with open(os.path.join(root, "packs", "state.json"), "w") as f:
    json.dump(state, f)
PY
# 27a 包清单预览：2 包；catalog 比对 stub-echo 在册 / demo-pack 不在册
P27="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/import/preview" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\",\"domain\":\"packs\"}")"
P27V="$(printf '%s' "$P27" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);const m=Object.fromEntries(j.catalog_match.map(c=>[c.pack_id,c.in_af_catalog]));console.log([j.packs.length,m['llm.stub-echo'],m['vl.demo-pack']].join(' '))})")"
expect_eq "$P27V" "2 true false" "27a 包清单预览缺项（清单/catalog 比对不符）"
# 27b confirmed → applied + 台账落盘 + 重复 noop
A27="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/import/apply" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\",\"domain\":\"packs\",\"confirmed\":true}")"
A27V="$(printf '%s' "$A27" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log([j.status,j.summary.packs].join(' '))})")"
expect_eq "$A27V" "applied 2" "27b 包清单导入 applied 缺项"
[ -f "$GW_ROOT/data/import_packs.json" ] || fail_exit "27b 包清单台账未落盘"
N27="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/import/apply" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\",\"domain\":\"packs\",\"confirmed\":true}" | json_field status)"
expect_eq "$N27" "noop" "27c 同指纹重复包清单导入应 noop"
pass "27 已装能力包清单导入域（预览/catalog 比对/applied 台账/noop 幂等）"

# 28. 升级演练（0.1.8 ③）：旧 schema 库替换现库 → 重启 → 启动钩子整代备份 + 迁移
"$T/prefix/bin/atlasfabric" stop --root "$GW_ROOT" >/dev/null
python3 - "$GW_ROOT" <<'PY'
import os, sqlite3, sys
db = sys.argv[1] + "/data/requests.db"
for suffix in ("", "-wal", "-shm"):
    p = db + suffix
    if os.path.exists(p):
        os.remove(p)
con = sqlite3.connect(db)
con.execute("CREATE TABLE requests (ts TEXT, route TEXT, model TEXT, upstream TEXT,"
            " status INTEGER, duration_ms INTEGER, request_bytes INTEGER,"
            " response_bytes INTEGER, error TEXT)")
con.execute("INSERT INTO requests VALUES ('2026-12-01T00:00:00Z','/v1/chat',"
            "'if-model-a','u-a',200,10,10,10,NULL)")
con.execute("PRAGMA user_version = 0")
con.commit()
con.close()
PY
"$T/prefix/bin/atlasfabric" start --port $GW_PORT --root "$GW_ROOT" >/dev/null
curl -sf "http://127.0.0.1:$GW_PORT/healthz" | grep -q '"ok": true' || fail_exit "28 旧库重启健康检查失败"
[ "$(ls "$GW_ROOT/data/backups" 2>/dev/null | wc -l | tr -d ' ')" = "1" ] || fail_exit "28 备份应恰好一代"
S28="$(python3 - "$GW_ROOT" <<'PY'
import sqlite3, sys
root = sys.argv[1]
import glob
bdir = glob.glob(root + "/data/backups/*")[0]
con = sqlite3.connect(bdir + "/data/requests.db")
n = con.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
con.close()
con = sqlite3.connect(root + "/data/requests.db")
v = con.execute("PRAGMA user_version").fetchone()[0]
rows = con.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
con.close()
print(n, v, rows)
PY
)"
expect_eq "$S28" "1 6 1" "28 备份保留旧形态（1 行）/ 现库迁移 v6（块4 T5 pool_summary 列 + 块10 O4 S6 provider 归属列）/ 原行保留"
pass "28 升级演练（启动钩子整代备份 + schema 迁移 + 原行保留）"

# 28b 回滚演练（终审 C1）：打包态 vendored python + vendored gateway 调
# upgrade.restore_data_root 整代回退 → 重启 → 再备份一代 + 再迁移。
# N1（Mac 评审）：运行时目录按平台推导（构建含 darwin-arm64 / linux-x64 双平台）
RT_DIR="$(ls -d "$GW_ROOT"/runtime/atlasfabric-runtime-* 2>/dev/null | head -1)"
[ -n "$RT_DIR" ] || fail_exit "28b 打包运行时目录缺失"
GW_PY="$RT_DIR/python/bin/python3.11"
[ -x "$GW_PY" ] || fail_exit "28b 打包运行时 python 缺失"
GW_PKG_DIR="$(dirname "$(dirname "$(readlink -f "$T/prefix/bin/atlasfabric")")")"
GW_GATEWAY="$GW_PKG_DIR/vendor/$(basename "$RT_DIR")/gateway"
[ -d "$GW_GATEWAY/atlasfabric_gateway" ] || fail_exit "28b 打包 gateway 包缺失"
BK28B="$(ls -d "$GW_ROOT"/data/backups/* | head -1)"

"$T/prefix/bin/atlasfabric" stop --root "$GW_ROOT" >/dev/null
# 漂移注入：备份代缺席的成员（packs-state）后写出来 + 陈旧 sidecar——restore 必须清除
printf '{"packs":{}}' > "$GW_ROOT/data/packs-state.json"
printf 'stale' > "$GW_ROOT/data/requests.db-wal"
R28B="$("$GW_PY" - "$GW_ROOT" "$BK28B" "$GW_GATEWAY" <<'PY'
import hashlib, json, sqlite3, sys
from pathlib import Path
sys.path.insert(0, sys.argv[3])
from atlasfabric_gateway import upgrade

root, backup = Path(sys.argv[1]), Path(sys.argv[2])
upgrade.restore_data_root(root, backup)

h = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
db = root / "data" / "requests.db"
assert not Path(str(db) + "-wal").exists(), "restore 后残留 -wal"
assert not Path(str(db) + "-shm").exists(), "restore 后残留 -shm"
manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))["members"]
for rel, present in manifest.items():
    if present:
        assert (root / rel).is_file(), f"在册成员缺失: {rel}"
        assert h(root / rel) == h(backup / rel), f"回填字节不符: {rel}"
    else:
        assert not (root / rel).exists(), f"缺席成员未被清除: {rel}"
con = sqlite3.connect(db)
v = con.execute("PRAGMA user_version").fetchone()[0]
n = con.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
con.close()
assert (v, n) == (0, 1), f"回退库形态不符: user_version={v} rows={n}"
print("restore-ok")
PY
)" || true
[ "$R28B" = "restore-ok" ] || fail_exit "28b restore 整代回退不符（见上方 traceback）"

"$T/prefix/bin/atlasfabric" start --port $GW_PORT --root "$GW_ROOT" >/dev/null
curl -sf "http://127.0.0.1:$GW_PORT/healthz" | grep -q '"ok": true' || fail_exit "28b 回退后重启健康检查失败"
[ "$(ls "$GW_ROOT/data/backups" | wc -l | tr -d ' ')" = "2" ] || fail_exit "28b 回退后应再备份一代（共 2 代）"
S28B="$(python3 - "$GW_ROOT" <<'PY'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1] + "/data/requests.db")
v = con.execute("PRAGMA user_version").fetchone()[0]
n = con.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
con.close()
print(v, n)
PY
)"
expect_eq "$S28B" "6 1" "28b 回退后重启应再迁移 v6（块4 T5 pool_summary 列 + 块10 O4 S6 provider 归属列）且原行保留"
pass "28b 回滚演练（打包态 restore_data_root 整代对账 + 重启再迁移）"

# 29. 块2 版本同步与编辑安全（0.1.12）：双编辑者代契约 + 外部坏候选门禁 +
#     重启重取基线。版本源 = GET /admin/config/version（块1 T4/T8）。
VER_JSON="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/config/version")"
echo "$VER_JSON" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);const ks=Object.keys(j).sort();const want=JSON.stringify(['config_version','instance','integrity','revisions']);if(JSON.stringify(ks)!==want)process.exit(1);if(/sk-/.test(s))process.exit(2);})"
[ $? -eq 0 ] || fail_exit "29a version 端点字段白名单/无秘密不符"
INST_A="$(echo "$VER_JSON" | json_field instance)"
TOK_A="$(echo "$VER_JSON" | json_field config_version)"
pass "29a version 端点形状（四字段白名单 / 无秘密）"

# 29b 双编辑者：B 读一代做草稿 → A 先提交（代前移）→ B 旧 expected 提交 409
#     携 current（B 页「只提示冲突、保留草稿」的服务端契约面）
P_BODY_B="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/profiles")"
P_REV_B="$(echo "$P_BODY_B" | json_field revision)"
echo "$P_BODY_B" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);j.profiles.u1.note='b-draft';require('fs').writeFileSync('$T/p29b-draft.json',JSON.stringify({expected_revision:j.revision,profiles:j.profiles}));})"
echo "$P_BODY_B" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);j.profiles.u1.note='a-committed';require('fs').writeFileSync('$T/p29a-commit.json',JSON.stringify({expected_revision:j.revision,profiles:j.profiles}));})"
curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/profiles" -H 'Content-Type: application/json' -d @"$T/p29a-commit.json" >/dev/null || fail_exit "29b A 提交失败"
CODE_409="$(curl -s -o "$T/p29b-resp.json" -w '%{http_code}' -X PUT "http://127.0.0.1:$GW_PORT/admin/profiles" -H 'Content-Type: application/json' -d @"$T/p29b-draft.json")"
expect_eq "$CODE_409" "409" "29b B 旧代提交期望 409"
node -e "const j=require('$T/p29b-resp.json');if(j.error!=='revision_conflict'||typeof j.current_revision!=='number')process.exit(1)" || fail_exit "29b 409 回执缺 current_revision"
pass "29b 双编辑者同代竞争（A 成功 / B 旧代 409 零写入携 current）"

# 29c 外部坏候选：直改 profiles.json（内容变 revision 不变）→ integrity
#     external_unversioned → 同代提交该域重建基线 → ok（T8 门禁的制品级回路）
python3 - "$GW_ROOT" <<'PY'
import json, sys
from pathlib import Path
p = Path(sys.argv[1]) / "config" / "profiles.json"
d = json.loads(p.read_text(encoding="utf-8"))
d["profiles"]["u1"]["note"] = "hand-edited-no-rev"
p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
PY
INTEG="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/config/version" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).integrity.profiles)})")"
expect_eq "$INTEG" "external_unversioned" "29c 坏候选应诊断为 external_unversioned"
P_NOW="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/profiles")"
echo "$P_NOW" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);require('fs').writeFileSync('$T/p29c-repair.json',JSON.stringify({expected_revision:j.revision,profiles:j.profiles}));})"
curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/profiles" -H 'Content-Type: application/json' -d @"$T/p29c-repair.json" >/dev/null || fail_exit "29c 同代修复提交失败"
INTEG2="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/config/version" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).integrity.profiles)})")"
expect_eq "$INTEG2" "ok" "29c 同代重建基线后应恢复 ok"
pass "29c 外部坏候选诊断 + 同代修复（integrity 回路）"

# 29d 重启重取基线：实例更换（不比较单调数字——T4-a）
"$T/prefix/bin/atlasfabric" stop --root "$GW_ROOT" >/dev/null
"$T/prefix/bin/atlasfabric" start --port $GW_PORT --root "$GW_ROOT" >/dev/null
curl -sf "http://127.0.0.1:$GW_PORT/healthz" | grep -q '"ok": true' || fail_exit "29d 重启健康检查失败"
VER_D="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/config/version")"
INST_D="$(echo "$VER_D" | json_field instance)"
TOK_D="$(echo "$VER_D" | json_field config_version)"
[ "$INST_D" != "$INST_A" ] || fail_exit "29d 重启后实例应更换（客户端按实例+版本重取基线）"
[ "$TOK_D" != "$TOK_A" ] || fail_exit "29d 重启后代令牌应更换"
pass "29d 重启重取基线（实例更换 / 令牌更换）"

# ── 块4 独立模型池（0.1.15：步 30）──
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
[ "$ROW30_CODE" = "200" ] || fail_exit "30a GET /api/requests 状态 $ROW30_CODE（体：$(head -c 400 "$T/row30.json" 2>/dev/null)）"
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
# 33. 冒烟三态：非流式 response 对象（instructions+input → Chat 映射复用
#     u1 直路面；output message 件 + usage 细分形）+ 流式 response.* 标准
#     事件序（created→output_item/delta→completed，无 [DONE] 哨兵）+ 状态
#     门禁 fail-closed（previous_response_id → 400 unsupported_stateful_
#     response；R-O2-2：0.1.19 无原生 responses 目标，一律映射 Chat）。
RESP33="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/v1/responses" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"demo-model","instructions":"e2e","input":"hi"}')"
echo "$RESP33" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{
  const j=JSON.parse(s);
  if(j.object!=='response'||j.status!=='completed')process.exit(1);
  if(!String(j.id).startsWith('resp_'))process.exit(2);
  const m=j.output[0];
  if(!m||m.type!=='message'||m.role!=='assistant')process.exit(3);
  if(!m.content[0]||m.content[0].type!=='output_text')process.exit(4);
  if(!m.content[0].text.includes('atlasfabric-e2e-ok'))process.exit(5);
  if(j.usage.input_tokens!==11||j.usage.output_tokens!==7
     ||j.usage.total_tokens!==18)process.exit(6);
  if(j.usage.input_tokens_details.cached_tokens!==3)process.exit(7);
})" || fail_exit "33a /v1/responses 非流式 response 对象异常"
pass "33a /v1/responses 非流式（response 对象 + output message 件 + usage 细分）"

SSE33="$(curl -sf -N --max-time 10 -X POST "http://127.0.0.1:$GW_PORT/v1/responses" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"demo-model","stream":true,"input":"hi"}')"
echo "$SSE33" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{
  if(s.includes('data: [DONE]'))process.exit(1);
  const ev=[];
  for(const b of s.split('\n\n')){
    let name=null,data=null;
    for(const line of b.split('\n')){
      if(line.startsWith('event: '))name=line.slice(7);
      else if(line.startsWith('data: '))data=line.slice(6);
    }
    if(name&&data)ev.push([name,JSON.parse(data)]);
  }
  const names=ev.map(e=>e[0]);
  if(names[0]!=='response.created'
     ||names[names.length-1]!=='response.completed')process.exit(2);
  for(const need of ['response.in_progress','response.output_item.added',
                     'response.content_part.added','response.output_text.delta',
                     'response.content_part.done','response.output_item.done'])
    if(!names.includes(need))process.exit(3);
  const done=ev[ev.length-1][1].response;
  const text=done.output[0].content.map(p=>p.text||'').join('');
  if(!text.includes('atlasfabric-e2e-ok'))process.exit(4);
  if(done.usage.input_tokens!==13||done.usage.output_tokens!==5)process.exit(5);
})" || fail_exit "33b /v1/responses 流式事件序异常"
pass "33b /v1/responses 流式（created→output_item/delta→completed，无 [DONE] 哨兵）"

CODE33="$(curl -s -o "$T/resp33c" -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/responses" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"demo-model","input":"hi","previous_response_id":"resp-e2e-state"}')"
expect_eq "$CODE33" "400" "33c 有状态 responses 请求应 400"
node -e "const j=JSON.parse(require('fs').readFileSync('$T/resp33c','utf8'));if(!j.error||j.error.code!=='unsupported_stateful_response')process.exit(1)" || fail_exit "33c 错误码应为 unsupported_stateful_response"
pass "33c 状态门禁 fail-closed（previous_response_id → 400 unsupported_stateful_response）"

# ── 块9 O3 S10 隔离 docker e2e（0.1.20：步 34）──
# 34. 容器引擎全链 happy path（A09 延续 docker 缺失 SKIP 先例）：安装
#     llm.stub-docker（synthetic_placeholder 占位条目必须带 image_override，
#     R-O3-2）→ 桥写 type:"docker" spec（pull_policy=never 持久化）→
#     start（docker run -d -p P:P）→ 数据面命中 → stop（容器删除）→ 卸载。
#     镜像在测试环境本地构建打标 af-synthetic/ 保留命名空间（合成占位、
#     脱敏红线；发射 --pull=never 永不外拉公共 registry）。SKIP 一律如实
#     标注（docker 缺失 / daemon 不可达 / 非 linux 宿主 / 本地无 python
#     基础镜像——离线约束不外拉）。取舍：最小单步版——端口在安装期由网关
#     动态指派且发射命令无端口 env 通道，镜像在安装后、发射前按 spec 端口
#     本地构建（ledger 顺带观察 c）。
if ! command -v docker >/dev/null 2>&1; then
  echo "SKIP 34 docker 容器引擎全链（docker 不在场——无 docker 环境，按 A09 记录）"
elif ! docker version >/dev/null 2>&1; then
  echo "SKIP 34 docker 容器引擎全链（docker daemon 不可达）"
elif [ "$(uname -s | tr '[:upper:]' '[:lower:]')" != "linux" ]; then
  echo "SKIP 34 docker 容器引擎全链（条目 platforms 门禁限 linux；darwin 全链归 M1 实装窗口）"
else
  BASE_IMG=""
  for cand in python:3-alpine python:3.11-alpine python:3.12-alpine python:3.13-alpine \
              python:3-slim python:3.11-slim python:3.12-slim python:3.13-slim \
              python:alpine python:3; do
    if docker image inspect "$cand" >/dev/null 2>&1; then BASE_IMG="$cand"; break; fi
  done
  if [ -z "$BASE_IMG" ]; then
    echo "SKIP 34 docker 容器引擎全链（docker 在场但本地无 python 基础镜像；离线约束不外拉——预拉 python:3-alpine 后可跑）"
  else
    INST34="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/packs/install" -H 'Content-Type: application/json' \
      -d '{"pack_id":"llm.stub-docker","image_override":"af-synthetic/stub-engine:0.1.20"}' | PACKS_JQ "j=>[j.pack_id,j.status].join(' ')")"
    expect_eq "$INST34" "llm.stub-docker preflight" "34 安装受理缺项"
    STAGE34=""
    for _ in $(seq 1 60); do
      STAGE34="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/packs/status" | PACKS_JQ "j=>{const r=j.packs.find(x=>x.pack_id==='llm.stub-docker');return r?r.stage:'none'}")"
      [ "$STAGE34" = "installed" ] && break
      [ "$STAGE34" = "failed" ] && fail_exit "34 安装落 failed（查 status error 行）"
      sleep 0.5
    done
    expect_eq "$STAGE34" "installed" "34 安装未达 installed"
    SPEC34="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/engines" | PACKS_JQ "j=>{const e=j.engines['llm.stub-docker'];return e?[e.type,e.image,e.pull_policy].join(' '):'missing'}")"
    expect_eq "$SPEC34" "docker af-synthetic/stub-engine:0.1.20 never" "34 桥写 docker spec 缺项"
    PORT34="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/engines" | PACKS_JQ "j=>j.engines['llm.stub-docker'].port")"
    case "$PORT34" in ''|*[!0-9]*) fail_exit "34 spec 端口异常: $PORT34";; esac
    # 合成镜像本地构建（Base 取本机已存在的 python 基础镜像；端口按 spec 烘焙）
    CTX34="$T/dockerctx"
    mkdir -p "$CTX34"
    cat > "$CTX34/Dockerfile" <<'DOCKERFILE'
ARG BASE_IMG
FROM ${BASE_IMG}
COPY stub_server.py /srv/stub_server.py
ARG LISTEN_PORT
ENV AF_STUB_PORT=${LISTEN_PORT}
CMD ["python3", "/srv/stub_server.py"]
DOCKERFILE
    cat > "$CTX34/stub_server.py" <<'PYEOF'
# 合成容器桩（e2e 专用；stdlib；绑定 0.0.0.0 供 -p 发布；脱敏合成值）
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("AF_STUB_PORT", "0"))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self._json(200, {"ok": True, "stub": "docker-engine"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        self._json(200, {
            "id": "chatcmpl-docker-stub",
            "choices": [{"message": {"role": "assistant",
                                     "content": "atlasfabric-docker-ok"}}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 3},
        })


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
PYEOF
    docker build --pull=false --build-arg BASE_IMG="$BASE_IMG" \
      --build-arg LISTEN_PORT="$PORT34" \
      -t af-synthetic/stub-engine:0.1.20 "$CTX34" >/dev/null \
      || fail_exit "34 合成镜像构建失败（BASE=$BASE_IMG）"
    START34="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/engines/llm.stub-docker/start" \
      | PACKS_JQ "j=>[j.status,String(j.container_id||'').length>0].join(' ')")"
    expect_eq "$START34" "started true" "34 容器启动缺项"
    CTN34="$(docker ps --filter "name=^af-llm.stub-docker$" --format '{{.Names}}')"
    expect_eq "$CTN34" "af-llm.stub-docker" "34 自有容器名缺项（af-<id> 红线）"
    CHAT34="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
      -H 'Authorization: Bearer sk-e2e-local-0000000000000000' -H 'Content-Type: application/json' \
      -d '{"model":"stub-docker-model","messages":[]}' | PACKS_JQ "j=>j.choices[0].message.content")"
    expect_eq "$CHAT34" "atlasfabric-docker-ok" "34 容器数据面缺项"
    STOP34="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/engines/llm.stub-docker/stop" | PACKS_JQ "j=>j.status")"
    expect_eq "$STOP34" "stopped" "34 容器停止缺项"
    CODE34="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
      -H 'Authorization: Bearer sk-e2e-local-0000000000000000' -H 'Content-Type: application/json' \
      -d '{"model":"stub-docker-model","messages":[]}')"
    expect_eq "$CODE34" "503" "34 容器停止后数据面应 503"
    CTN34B="$(docker ps -a --filter "name=^af-llm.stub-docker$" --format '{{.Names}}')"
    expect_eq "$CTN34B" "" "34 停止后容器应已删除"
    REM34="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/packs/uninstall" \
      -H 'Content-Type: application/json' -d '{"pack_id":"llm.stub-docker","confirmed":true}' | PACKS_JQ "j=>[j.pack_id,j.status].join(' ')")"
    expect_eq "$REM34" "llm.stub-docker removed" "34 卸载缺项"
    ENG34="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/engines" | PACKS_JQ "j=>String('llm.stub-docker' in j.engines)")"
    expect_eq "$ENG34" "false" "34 卸载后桥条目应消失"
    pass "34 docker 容器引擎全链（安装 override→桥写 spec→start→数据面→stop→卸载；镜像本地合成不外拉，BASE=$BASE_IMG）"
  fi
fi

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
OAUTH_LOG="$T/oauth-stub.log"
python3 "$SCRIPT_DIR/stub-oauth.py" --port 0 >"$OAUTH_LOG" &
OAUTH_STUB_PID=$!
for _ in $(seq 1 50); do
  [ -n "$OAUTH_PORT" ] || OAUTH_PORT="$(awk '/listening-port/{print $2}' "$OAUTH_LOG" 2>/dev/null || true)"
  if [ -n "$OAUTH_PORT" ] \
     && curl -sf -o /dev/null "http://127.0.0.1:$OAUTH_PORT/" 2>/dev/null \
     && curl -sf -o /dev/null "http://127.0.0.1:$RL_PORT/" 2>/dev/null; then break; fi
  sleep 0.1
done
case "$OAUTH_PORT" in ''|*[!0-9]*) fail_exit "35 合成 OAuth 桩未就绪（无端口）";; esac
echo "== 35 合成桩就绪（OAuth 随机端口 :$OAUTH_PORT + 限流头桩 :$RL_PORT）"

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
expect_eq "$ST35" "done" "35d device flow 未完成（轮询态 $ST35）"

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
MODE35="$(stat -c '%a' "$GW_ROOT/secrets/oauth/$ACCT35.json")"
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

# 36. 托盘伴侣协议链（块12 O6 S5）：JSON 行协议端到端零桌面依赖
#     a) 无头静默跳过（R-O6-2）；b/c) helper 缺席降级链（helper 解析
#     None → linux gdbus 骨架回退——有 SNI watcher 的真桌面会真正注册
#     并常驻循环，故 watcher 在场时 SKIP 此两小步归手工验收；d) 在场
#     即坏 fail-visible rc 1；e) 在场可用——假 helper 读状态行断言线形
#     （v1/state/三态/只读菜单三项=A08 分型钉）后回 quit_tray，对真实
#     运行态网关全链 rc 0；f) open 经 BROWSER=/bin/true 消费 URL。
TH36="$(mktemp -d)"
GATEWAY_BIN="$T/prefix/bin/atlasfabric"

# 36a 无头：无 DISPLAY/WAYLAND_DISPLAY → rc 0 零输出
OUT36A="$(env -u DISPLAY -u WAYLAND_DISPLAY "$GATEWAY_BIN" tray \
  --root "$GW_ROOT" --port "$GW_PORT" 2>&1)" || fail_exit "36a 无头 tray 应 rc 0"
[ -z "$OUT36A" ] || fail_exit "36a 无头 tray 应零输出（实得: $OUT36A）"
pass "36a tray 无头静默跳过（R-O6-2）"

WATCHER36="$(gdbus call --session --dest org.freedesktop.DBus --object-path \
  /org/freedesktop/DBus --method org.freedesktop.DBus.NameHasOwner \
  org.kde.StatusNotifierWatcher 2>/dev/null | grep -c '(true' || true)"
if ! command -v gdbus >/dev/null 2>&1; then
  # gdbus 缺席环境：降级链终点=fail-visible rc 1（S2 契约：gdbus 不在
  # PATH=托盘不可用如实报错，不静默假装成功）
  # 0.1.27：linux ELF 工件入树后「helper 缺席」不再能靠缺省解析达成——
  # 显式 ATLASFABRIC_TRAY_HELPER=/nonexistent 模拟缺席（36c 既有惯例）
  ERR36B="$(env -u WAYLAND_DISPLAY ATLASFABRIC_TRAY_HELPER=/nonexistent/af-tray-helper DISPLAY=:1 \
    "$GATEWAY_BIN" tray --root "$GW_ROOT" --port "$GW_PORT" 2>&1 >/dev/null)" \
    && fail_exit "36b gdbus 缺席应 fail-visible rc 1"
  echo "$ERR36B" | grep -q 'tray_unavailable' || fail_exit "36b 应报 tray_unavailable"
  pass "36b tray helper 缺席 + gdbus 缺席 → fail-visible rc 1（S2 契约）"
  echo "SKIP 36c 覆盖路径降级（与 36b 同链，gdbus 缺席环境已覆盖终点语义）"
elif [ "$WATCHER36" != "0" ]; then
  echo "SKIP 36b/36c helper 缺席降级链（真桌面 SNI watcher 在场——会真实注册常驻，归手工验收清单）"
else
  # 36b helper 缺席（0.1.27 起 ELF 入树——显式覆盖模拟缺席）→ gdbus 骨架回退静默 0
  OUT36B="$(env -u WAYLAND_DISPLAY ATLASFABRIC_TRAY_HELPER=/nonexistent/af-tray-helper DISPLAY=:1 "$GATEWAY_BIN" tray \
    --root "$GW_ROOT" --port "$GW_PORT" 2>&1)" || fail_exit "36b helper 缺席降级应 rc 0"
  [ -z "$OUT36B" ] || fail_exit "36b 降级链应静默（实得: $OUT36B）"
  pass "36b tray helper 缺席 → linux gdbus 骨架回退静默 0（无 watcher 环境）"
  # 36c 覆盖路径显式不存在 → 同一降级语义
  OUT36C="$(env -u WAYLAND_DISPLAY ATLASFABRIC_TRAY_HELPER=/nonexistent/af-tray-helper DISPLAY=:1 \
    "$GATEWAY_BIN" tray --root "$GW_ROOT" --port "$GW_PORT" 2>&1)" \
    || fail_exit "36c 覆盖路径不存在降级应 rc 0"
  [ -z "$OUT36C" ] || fail_exit "36c 降级链应静默（实得: $OUT36C）"
  pass "36c tray ATLASFABRIC_TRAY_HELPER 指向缺席制品 → 同一降级语义"
fi

# 36d helper 在场即坏：spawn 成功 → 立即 EOF → fail-visible rc 1
printf '#!/bin/sh\nexit 1\n' > "$TH36/broken-helper"
chmod +x "$TH36/broken-helper"
ERR36D="$(env ATLASFABRIC_TRAY_HELPER="$TH36/broken-helper" DISPLAY=:1 \
  "$GATEWAY_BIN" tray --root "$GW_ROOT" --port "$GW_PORT" 2>&1 >/dev/null)" \
  && fail_exit "36d 在场即坏 helper 应 fail-visible rc 1"
echo "$ERR36D" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{
  const j=JSON.parse(s.trim().split('\n').pop());
  if(j.error!=='tray_unavailable')process.exit(1);
})" || fail_exit "36d fail-visible 应 stderr JSON tray_unavailable"
pass "36d tray helper 在场即坏 → fail-visible rc 1（stderr JSON）"

# 36e helper 在场可用：读首行状态断言线形 → 回 quit_tray → 对真实网关全链 0
cat > "$TH36/fake-helper" <<'SH36E'
#!/bin/sh
# 假助手：读首行状态 → node 断言线形 → 侧录留证 → 回 quit_tray 事件行
# （sidecar 路径经 FAKE_TRAY_SIDECAR 环境变量——tray CLI 无位参面）
sidecar="$FAKE_TRAY_SIDECAR"
IFS= read -r line
printf '%s\n' "$line" >> "$sidecar"
printf '%s' "$line" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{
  const j=JSON.parse(s);
  if(j.v!==1||j.type!=='state')process.exit(1);
  if(!['running','degraded','stopped'].includes(j.state))process.exit(2);
  if(j.owned!==false)process.exit(3);           // 独立 tray 只读分型
  if(!Array.isArray(j.menu)||j.menu.length!==3)process.exit(4); // A08：三项只读
  if(!j.menu.every(m=>m.id&&m.label&&m.action))process.exit(5);
})" || exit 9
printf '{"v":1,"type":"event","action":"quit_tray"}\n'
# 退出托盘动作后仍读尽 stdin（Python 侧关管道 → 本进程 EOF 退出）
cat > /dev/null
SH36E
chmod +x "$TH36/fake-helper"
SC36="$TH36/sidecar.jsonl"
env -u WAYLAND_DISPLAY ATLASFABRIC_TRAY_HELPER="$TH36/fake-helper" \
  FAKE_TRAY_SIDECAR="$SC36" DISPLAY=:1 \
  "$GATEWAY_BIN" tray --root "$GW_ROOT" --port "$GW_PORT" \
  > /dev/null 2>&1 || fail_exit "36e 协议链全链应 rc 0"
[ -s "$SC36" ] || fail_exit "36e 侧录应含状态行"
grep -q '"type":"state"' "$SC36" || fail_exit "36e 侧录应为状态推送行"
pass "36e tray 协议链端到端（真实网关状态 → JSON 行 → quit_tray 干净退出；只读菜单三项=A08 分型钉）"

# 36f open：BROWSER=/bin/true 消费 URL（无头 CI 零副作用）
env -u DISPLAY -u WAYLAND_DISPLAY BROWSER=/bin/true "$GATEWAY_BIN" open \
  --root "$GW_ROOT" --port "$GW_PORT" > /dev/null 2>&1 \
  || fail_exit "36f open 应 rc 0（BROWSER=/bin/true）"
pass "36f open 打开控制台 URL（BROWSER 覆盖零副作用）"

# 36g Bug A（M1 0.1.24 实证：JS 启动器丢 --tray 旗标，owned 托盘形态不可达）
# ——buildStartArgs 旗标透传单元断言（lib.cjs 直接 require；npm prefix 安装
# 下 GATEWAY_BIN 是符号链接，lib.cjs 须经 realpath 定位到真实包 bin/ 旁）
LIB36G="$(node -e 'const fs=require("fs"),p=require("path");console.log(p.join(p.dirname(fs.realpathSync(process.argv[1])),"lib.cjs"))' "$GATEWAY_BIN")"
node -e '
const { buildStartArgs } = require(process.argv[1]);
const withTray = buildStartArgs({ root: "/tmp/r", host: "127.0.0.1", port: 9200, console: "/c.html", tray: true });
if (!withTray.includes("--tray")) { console.error("buildStartArgs 缺 --tray: " + withTray.join(" ")); process.exit(1); }
const noTray = buildStartArgs({ root: "/tmp/r", host: "127.0.0.1", port: 9200 });
if (noTray.includes("--tray")) { console.error("未请求 tray 不得携带 --tray"); process.exit(1); }
' "$LIB36G" || fail_exit "36g buildStartArgs tray 透传"
pass "36g 启动器 buildStartArgs --tray 旗标透传（Bug A 修正钉）"

# 36h Bug A 端到端：launcher start --tray → 子进程 argv 实携 --tray（ps 实证）
TH36H="$T/r36h"
cleanup_36h() { "$GATEWAY_BIN" stop --root "$TH36H" >/dev/null 2>&1 || true; \
  pkill -f "atlasfabric_gateway --root $TH36H" 2>/dev/null || true; rm -rf "$TH36H"; }
OUT36H="$(env -u DISPLAY -u WAYLAND_DISPLAY "$GATEWAY_BIN" start --root "$TH36H" --port 9193 --tray)" \
  || { cleanup_36h; fail_exit "36h start --tray 应 rc 0"; }
PID36H="$(printf '%s' "$OUT36H" | node -pe 'JSON.parse(require("fs").readFileSync(0, "utf8")).pid')"
ps -o args= -p "$PID36H" | grep -q -- '--tray' \
  || { cleanup_36h; fail_exit "36h 网关子进程 argv 未携 --tray（旗标仍被丢弃）"; }
pass "36h launcher start --tray 端到端（子进程 argv 实携旗标）"
cleanup_36h

rm -rf "$TH36"

echo "PRODUCT-E2E PASS"
