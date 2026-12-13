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
