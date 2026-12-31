# 22. 能力包（0.1.5 P3）：目录 → 安装（桥写 engines.json）→ 引擎启动 → 数据面 → 卸载序列 → 重装 → 收尾
# 块9 O3 S5：目录增三个容器条目（stub-docker/ninfer=linux、darwin-stub=darwin）；
# 块11 O5 S1：增两 darwin 原生进程形态合成占位（mlx-synth/llama-cpp-metal-synth，实装归 M1）；
# 0.1.72 P2：增两正式受管条目（llm.atlasinfer=linux、llm.llama-cpp-metal=darwin）。
# 列表面全集可见（平台门禁在安装面 409，不隐藏条目）——按 pack_id 集合断言
# （宿主无关），首条仍为 stub-echo（对齐 CI 首跑「目录缺项」过期期望）。
CAT_SET="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/packs/catalog" | PACKS_JQ "j=>j.packs.map(p=>p.pack_id).sort().join(' ')")"
expect_eq "$CAT_SET" "llm.atlasinfer llm.darwin-stub llm.llama-cpp-metal llm.llama-cpp-metal-synth llm.mlx-synth llm.ninfer llm.stub-docker llm.stub-echo" "目录条目集缺项"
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
# 形状断言在 common（平台无关）；平台 os 字段值断言在 darwin/linux 套件（#121）
OPT="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/deploy/options" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log([j.capabilities.length,j.engines.map(e=>e.id).join(','),j.engines.every(e=>typeof e.available==='boolean'),Object.values(j.deployment_modes).every(m=>m.length===1&&m[0]==='packs-catalog')].join(' '))})")"
expect_eq "$OPT" "5 llama_cpp,vllm,sglang,docker true true" "向导 options 缺项"
SR="$(curl -s -D "$T/wiz_hdr" -o "$T/wiz_body" -w '%{http_code}' "http://127.0.0.1:$GW_PORT/admin/deploy/search")"
expect_eq "$SR" "400" "search 缺 q 应 400"
grep -qi "no-store" "$T/wiz_hdr" || fail_exit "search 响应缺 Cache-Control: no-store"
node -e "const j=JSON.parse(require('fs').readFileSync('$T/wiz_body','utf8'));if(j.code!=='invalid_request')process.exit(1)" || fail_exit "search 错误码缺项"
SR2="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$GW_PORT/admin/deploy/search?q=a..b")"
expect_eq "$SR2" "400" "search 路径穿越拒 400"
pass "23 部署向导（options 平台自适应 / search 错误契约 no-store / 不出网）"

