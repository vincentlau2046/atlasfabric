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

