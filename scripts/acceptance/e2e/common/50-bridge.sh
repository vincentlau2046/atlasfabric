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

