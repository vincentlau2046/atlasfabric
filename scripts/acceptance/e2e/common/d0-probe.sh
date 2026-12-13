# 0.1.29（#128 评审 裁决②）：provider-test 打包态黑盒回归（common 层，平台无关）。
# 探针取值链/分级/分阶段字段在打包产品上端到端可用——pytest 矩阵（8 格）之上
# 的安装面回归。桩上游复用 fixtures STUB_PORT（cloud-model-1 在册）。
# 平台纪律：本文件禁平台逻辑（CI lint 钉）；${VAR} 全包裹（bash 3.2 全角地雷）。

# d0-1 探针模型取厂家自身 enabled_models（绝不硬编码公共模型名）+ 分级/分阶段字段
curl -sf -X POST "http://127.0.0.1:${GW_PORT}/admin/cloud/providers" \
  -H 'Content-Type: application/json' \
  -d "{\"name\":\"probe-e2e\",\"api_key\":\"sk-probe-e2e-1\",\"openai_base\":\"http://127.0.0.1:${STUB_PORT}/v1\"}" \
  | grep -q '"added"' || fail_exit "d0 加 provider 失败"
curl -sf -X POST "http://127.0.0.1:${GW_PORT}/admin/cloud/provider-models" \
  -H 'Content-Type: application/json' \
  -d '{"provider":"probe-e2e","action":"enable","model":"cloud-model-1"}' \
  | grep -q 'routable_count' || fail_exit "d0 enable 模型失败"
curl -sf -X POST "http://127.0.0.1:${GW_PORT}/admin/cloud/provider-test" \
  -H 'Content-Type: application/json' -d '{"provider":"probe-e2e"}' > "${T}/d0-test1.json"
grep -q '"pass": true' "${T}/d0-test1.json" || fail_exit "d0-1 探测应 pass"
grep -q '"grade": "available"' "${T}/d0-test1.json" || fail_exit "d0-1 grade=available 缺项"
grep -q '"overall": "available"' "${T}/d0-test1.json" || fail_exit "d0-1 overall=available 缺项"
PROBE_MODEL="$(node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);const r=j.results[0];console.log(r.stages&&r.stages.completion?r.stages.completion.model:'MISSING')})" < "${T}/d0-test1.json")"
expect_eq "${PROBE_MODEL}" "cloud-model-1" "d0-1 探针模型应取厂家 enabled_models（绝非 gpt-4o-mini）"
STAGE_AUTH="$(node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log(j.results[0].stages.listing.auth.startsWith('Bearer ****')?'masked':'leaked')})" < "${T}/d0-test1.json")"
expect_eq "${STAGE_AUTH}" "masked" "d0-1 分阶段头型应脱敏（零明文 key）"
pass "d0-1 provider-test 黑盒：探针取 enabled_models + grade/overall/stages 在场且脱敏"

# d0-2 不可达上游：error + grade 如实（不谎报）
curl -sf -X POST "http://127.0.0.1:${GW_PORT}/admin/cloud/providers" \
  -H 'Content-Type: application/json' \
  -d "{\"name\":\"probe-e2e-dead\",\"api_key\":\"sk-probe-e2e-2\",\"openai_base\":\"http://127.0.0.1:1/v1\"}" \
  | grep -q '"added"' || fail_exit "d0-2 加死 base provider 失败"
curl -sf -X POST "http://127.0.0.1:${GW_PORT}/admin/cloud/provider-models" \
  -H 'Content-Type: application/json' \
  -d '{"provider":"probe-e2e-dead","action":"enable","model":"cloud-model-1"}' \
  | grep -q 'routable_count' || fail_exit "d0-2 enable 模型失败"
CODE_D0_2="$(curl -s -o "${T}/d0-test2.json" -w '%{http_code}' -X POST "http://127.0.0.1:${GW_PORT}/admin/cloud/provider-test" \
  -H 'Content-Type: application/json' -d '{"provider":"probe-e2e-dead"}')"
expect_eq "${CODE_D0_2}" "200" "d0-2 provider-test HTTP 200（结果级报错）"
grep -q '"grade": "error"' "${T}/d0-test2.json" || fail_exit "d0-2 grade=error 缺项"
D0_2_MSG="$(node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log(j.results[0].message.includes('不可达')?'unreachable':'other')})" < "${T}/d0-test2.json")"
expect_eq "${D0_2_MSG}" "unreachable" "d0-2 不可达语义缺项（JSON 转义面用 node 解析）"
pass "d0-2 provider-test 黑盒：不可达上游 error+grade 如实"

# d0-3 无模型厂家：listing-only + grade=unverified_inference（基础连接≠推理已验证）
curl -sf -X POST "http://127.0.0.1:${GW_PORT}/admin/cloud/providers" \
  -H 'Content-Type: application/json' \
  -d "{\"name\":\"probe-e2e-nomodel\",\"api_key\":\"sk-probe-e2e-3\",\"openai_base\":\"http://127.0.0.1:${STUB_PORT}/v1\"}" \
  | grep -q '"added"' || fail_exit "d0-3 加无模型 provider 失败"
curl -sf -X POST "http://127.0.0.1:${GW_PORT}/admin/cloud/provider-test" \
  -H 'Content-Type: application/json' -d '{"provider":"probe-e2e-nomodel"}' > "${T}/d0-test3.json"
grep -q '"grade": "unverified_inference"' "${T}/d0-test3.json" || fail_exit "d0-3 grade=unverified_inference 缺项"
NOMODEL_COMPLETED="$(node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);const r=j.results[0];console.log(r.stages&&r.stages.completion?'probed':'listing-only')})" < "${T}/d0-test3.json")"
expect_eq "${NOMODEL_COMPLETED}" "listing-only" "d0-3 无模型不得外发补全（I-E6 语义保持）"
pass "d0-3 provider-test 黑盒：无模型 listing-only + 推理未验证分级"

# d0-4 裸 base 约定：openai 面列模型/补全路径含 /v1 前缀（0.1.30 首项——探测⇔路由
# 路径层一致；0.1.29 残余假红修复的黑盒钉）。stages.path=网关自报请求路径。
curl -sf -X POST "http://127.0.0.1:${GW_PORT}/admin/cloud/providers" \
  -H 'Content-Type: application/json' \
  -d "{\"name\":\"probe-e2e-bare\",\"api_key\":\"sk-probe-e2e-4\",\"openai_base\":\"http://127.0.0.1:${STUB_PORT}\"}" \
  | grep -q '"added"' || fail_exit "d0-4 加裸 base provider 失败"
curl -sf -X POST "http://127.0.0.1:${GW_PORT}/admin/cloud/provider-models" \
  -H 'Content-Type: application/json' \
  -d '{"provider":"probe-e2e-bare","action":"enable","model":"cloud-model-1"}' \
  | grep -q 'routable_count' || fail_exit "d0-4 enable 模型失败"
curl -sf -X POST "http://127.0.0.1:${GW_PORT}/admin/cloud/provider-test" \
  -H 'Content-Type: application/json' -d '{"provider":"probe-e2e-bare"}' > "${T}/d0-test4.json"
D0_4_PATHS="$(node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);const st=j.results[0].stages;console.log([st.listing.path,st.completion.path].join(' '))})" < "${T}/d0-test4.json")"
expect_eq "${D0_4_PATHS}" "/v1/models /v1/chat/completions" "d0-4 裸 base 探针路径应 /v1 前缀（列模型+补全）"
pass "d0-4 provider-test 黑盒：裸 base 四路径位 /v1 前缀归一（探测⇔路由同形）"
