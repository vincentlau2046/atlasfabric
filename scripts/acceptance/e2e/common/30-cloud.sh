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

