#!/usr/bin/env bash
# P0-3=G3 parity 对拍编排器（plan §3）：同一合成请求矩阵打两实例，抽取前后逐字同。
# 用法：p03-split-parity.sh <tgzA> <tgzB> [--engine]
#   --engine  附 tier1 引擎直发格（stub-engine.py，20-engines 同款装法）
# 自证模式（T1 验收）：两参同一 tgz → 双跑须全同；--selfproof 追加探针轮
# （对 B 包补丁一字节 → 须检出差异；还原后复跑须全同）。
# 掩码外零差异=PASS；exit=差异格数。同端口顺序双跑（GW/US/ENG 两轮复用，
# 掩码面最小化——id 族/时间戳/时延/指纹类由比对器归一）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TGZ_A="${1:?usage: p03-split-parity.sh <tgzA> <tgzB> [--engine]}"
TGZ_B="${2:?usage: p03-split-parity.sh <tgzA> <tgzB> [--engine]}"
ENGINE=0; SELFPROOF=0
for a in "${@:3}"; do
  [ "$a" = "--engine" ] && ENGINE=1
  [ "$a" = "--selfproof" ] && SELFPROOF=1
done

WORK="$(mktemp -d /tmp/af-parity.XXXXXX)"
GW_PORT=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()')
US_PORT=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()')
ENG_PORT=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()')
GW="http://127.0.0.1:$GW_PORT"
AUTH="Authorization: Bearer sk-parity-key-000000000000"
KEYFILE=""

cleanup() {
  [ -n "${KEYFILE:-}" ] && node "$KEYFILE" stop --root "${ROOTDIR:-}" >/dev/null 2>&1 || true
  pkill -f "p03-parity-stub.py --port $US_PORT" 2>/dev/null || true
  [ "$ENGINE" = 1 ] && pkill -f "stub-engine.py --port $ENG_PORT" 2>/dev/null || true
  pkill -f "atlasfabric_gateway --root $WORK" 2>/dev/null || true
}
trap cleanup EXIT

# jf <field> —— stdin JSON 取字段（比对器同款 python）
jf() { python3 -c "import json,sys;print(json.load(sys.stdin).get('$1',''))"; }

wait_up() { # wait_up <url> <tries>
  for _ in $(seq 1 "${2:-50}"); do
    [ "$(curl -sS -o /dev/null -w '%{http_code}' "$1" 2>/dev/null)" = "200" ] && return 0
    sleep 0.3
  done
  echo "FATAL: $1 not up" >&2; return 1
}

run_one() { # run_one <tag> <tgz> [reuse]
  local TAG="$1" TGZ="$2" REUSE="${3:-}"
  local PKG="$WORK/pkg-$TAG" RUN="$WORK/run-$TAG" ROOT="$WORK/root-$TAG"
  rm -rf "$RUN" "$ROOT"          # 每轮全新 root——自证 restore/probe 轮不得继承状态
  mkdir -p "$RUN/cases" "$RUN/root"
  if [ "$REUSE" != "reuse" ]; then
    rm -rf "$PKG"; mkdir -p "$PKG"
    tar -xzf "$TGZ" -C "$PKG"
  fi
  KEYFILE="$(find "$PKG" -name atlasfabric.cjs | head -1)"
  ROOTDIR="$ROOT"

  # 桩上游（记录形）+ 可选引擎
  python3 "$SCRIPT_DIR/p03-parity-stub.py" --port "$US_PORT" \
    --record "$RUN/upstream.jsonl" >/dev/null 2>&1 &
  wait_up "http://127.0.0.1:$US_PORT/v1/models" 30
  if [ "$ENGINE" = 1 ]; then
    python3 "$SCRIPT_DIR/stub-engine.py" --port "$ENG_PORT" --mode healthy \
      >/dev/null 2>&1 &
  fi
  # 网关（no-tray：无头对拍零托盘副作用）
  node "$KEYFILE" start --root "$ROOT" --port "$GW_PORT" --no-tray \
    > "$RUN/start.json" 2>"$RUN/start.err" || {
      echo "FATAL: gateway start failed ($TAG)"; cat "$RUN/start.err"; return 1; }
  wait_up "$GW/healthz" 100
  # 探针腿（仅自证 probe 轮）：gatewaySourceDir=vendor/<runtime>/gateway（lib.cjs
  # PYTHONPATH 语义）——pkg 内三份 server.py（package/gateway + 两 vendored 运行时
  # 副本）全量注入，消除 live 副本命中不定（R4/R5 教训：打 staging 死树=漏检）。
  # 注入后停机复启（PYTHONPATH 直读 pkg，无 runtime 缓存面）。
  if [ "${PROBE:-0}" = 1 ]; then
    node "$KEYFILE" stop --root "$ROOT" >/dev/null 2>&1 || true
    sleep 1
    local HIT=0 RTF
    for RTF in $(find "$PKG" -name server.py 2>/dev/null); do
      python3 - "$RTF" <<'PY' && HIT=1
import sys
p = sys.argv[1]
s = open(p).read()
if '"invalid_api_key"' in s:
    # 全量替换——首处出现可能是注释/默认值，401 实际发射点(_guard_api_key)
    # 在后位出现（R7 教训：replace 1 处=改在非执行位）
    open(p, "w").write(s.replace('"invalid_api_key"', '"invalid_api_keyX"'))
    sys.exit(0)
sys.exit(1)
PY
    done
    [ "$HIT" = 1 ] || { echo "FATAL: 探针未命中任何 server.py" >&2; return 1; }
    node "$KEYFILE" start --root "$ROOT" --port "$GW_PORT" --no-tray \
      > "$RUN/start2.json" 2>"$RUN/start2.err" || {
        echo "FATAL: gateway restart failed (probe)"; cat "$RUN/start2.err"; return 1; }
    wait_up "$GW/healthz" 100
  fi

  # ── 请求矩阵（setup+用例同列——每格 status+body 全比对）──────────────
  local REV  ENGREV
  case_call() { # case_call <TAG> <METHOD> <PATH> [JSON] [AUTH|noauth]
    local t="$1" m="$2" p="$3" d="${4:-}" au="${5:-auth}"
    local hdr=() extra=()
    [ "$au" = "auth" ] && hdr=(-H "$AUTH")
    [ -n "$d" ] && extra=(-H 'Content-Type: application/json' -d "$d")
    local code
    code="$(curl -sS -o "$RUN/cases/$t.body" -w '%{http_code}' \
      -X "$m" "$GW$p" "${hdr[@]}" "${extra[@]+"${extra[@]}"}" 2>/dev/null || true)"
    printf '%s' "$code" > "$RUN/cases/$t.status"
  }
  REV="$(curl -sS "$GW/admin/pools" | jf revision)"
  ENGREV=0
  case_call S01 PUT  /admin/keys '{"expected_revision":0,"keys":[{"id":"t","key":"sk-parity-key-000000000000"}]}'
  case_call S02 POST /admin/cloud/providers "{\"name\":\"parity-prov\",\"api_key\":\"sk-parity-up\",\"enabled\":true,\"openai_base\":\"http://127.0.0.1:$US_PORT\"}"
  case_call S02B POST /admin/cloud/providers "{\"name\":\"parity-prov-2\",\"api_key\":\"sk-parity-up2\",\"enabled\":true,\"openai_base\":\"http://127.0.0.1:$US_PORT\"}"
  case_call S03 POST /admin/cloud/discover '{"provider":"parity-prov"}'
  case_call S04 POST /admin/cloud/provider-models '{"provider":"parity-prov","action":"enable","model":"stub-model-a"}'
  case_call S05 GET  /admin/pools
  case_call S06 PUT  /admin/pools "{\"expected_revision\":$REV,\"pools\":{\"fabric-parity\":{\"enabled\":true,\"strategy\":\"priority_failover\",\"allowed_locations\":[\"cloud\"],\"allow_cross_location\":false,\"max_attempts\":3,\"deadline_ms\":60000,\"candidates\":[{\"id\":\"c1\",\"priority\":1,\"kind\":\"cloud\",\"provider\":\"parity-prov\",\"model_id\":\"stub-model-a\"}]}}}"
  if [ "$ENGINE" = 1 ]; then
    case_call S07 PUT  /admin/engines "{\"expected_revision\":$ENGREV,\"engines\":{\"e1\":{\"type\":\"vllm\",\"models\":[\"engine-model-1\"],\"port\":$ENG_PORT,\"gpu_role\":\"exclusive\",\"launch\":{\"argv\":[\"python3\",\"$SCRIPT_DIR/stub-engine.py\",\"--port\",\"$ENG_PORT\",\"--mode\",\"healthy\"]},\"ready_timeout\":10,\"sleep\":{\"enabled\":true}}}}"
    case_call S08 POST /admin/engines/e1/start
  fi
  # 管理面（cloud=A 块/pools=B 块/留守 other 全触）
  case_call C01 GET  /v1/models
  case_call C02 GET  /admin/cloud/providers
  case_call C03 GET  /admin/cloud/presets
  case_call C04 GET  /admin/oauth/accounts
  case_call C05 GET  /admin/pools/status
  case_call C06 POST /admin/pools/dry-run '{"pool":"fabric-parity","protocol":"openai"}'
  case_call C07 POST /admin/pools/servable-models '{"pool":"fabric-parity"}'
  case_call C08 POST /admin/pools/real-test '{"pool":"fabric-parity"}'
  # 数据面（留守 _handle_inference 双域全形态）
  case_call C09 POST /v1/chat/completions '{"model":"fabric-parity","max_tokens":8,"messages":[{"role":"user","content":"hi"}]}' auth
  case_call C10 POST /v1/chat/completions '{"model":"stub-model-a","max_tokens":8,"messages":[{"role":"user","content":"hi"}]}' auth
  case_call C11 POST /v1/chat/completions '{"model":"fabric-parity","max_tokens":8,"stream":true,"messages":[{"role":"user","content":"hi"}]}' auth
  case_call C12 POST /v1/chat/completions '{"model":"stub-model-a","max_tokens":8,"stream":true,"messages":[{"role":"user","content":"hi"}]}' auth
  case_call C13 POST /v1/messages '{"model":"stub-model-a","max_tokens":8,"messages":[{"role":"user","content":"hi"}]}' auth
  case_call C14 POST /v1/chat/completions '{"model":"no-such-model","max_tokens":8,"messages":[{"role":"user","content":"hi"}]}' auth
  case_call C15 POST /v1/chat/completions '{"model":"fabric-parity","max_tokens":8,"messages":[{"role":"user","content":"hi"}]}' noauth
  # 错误信封（P03-PAR-409=A5 现状路径殿后：fingerprint CAS，改 key+过期指纹
  # → 409 且凭据实际已写（A5 缺陷现状冻结，secrets/ 快照如实捕捉））
  case_call C16 POST /admin/cloud/providers "{\"name\":\"parity-prov\",\"api_key\":\"x\",\"enabled\":true,\"openai_base\":\"http://127.0.0.1:$US_PORT\"}"
  case_call C17 POST /admin/cloud/providers '{"name":"parity-bad","api_key":"x","enabled":true,"openai_base":"ftp://x"}'
  # fingerprint CAS 链：learn（过期指纹探针→409 携现值）→ 正路径 → A5 冻结殿后
  learn_fp() {
    case_call CFL POST /admin/cloud/provider-update '{"name":"parity-prov","expected_config_fingerprint":"0000000000000000","timeout":601}'
    python3 -c "import json;print(json.load(open('$RUN/cases/CFL.body'))['config_fingerprint'])"
  }
  FP0="$(learn_fp)"
  case_call C18L POST /admin/cloud/provider-update "{\"name\":\"parity-prov\",\"expected_config_fingerprint\":\"$FP0\",\"timeout\":601}"
  FP1="$(learn_fp)"
  case_call C19 POST /admin/cloud/provider-alias "{\"provider\":\"parity-prov\",\"alias\":\"pa\",\"target\":\"stub-model-a\",\"expected_config_fingerprint\":\"$FP1\"}"
  case_call C22 POST /v1/chat/completions '{"model":"pa","max_tokens":8,"messages":[{"role":"user","content":"hi"}]}' auth
  [ "$ENGINE" = 1 ] && case_call C23 POST /v1/chat/completions '{"model":"engine-model-1","max_tokens":8,"messages":[{"role":"user","content":"hi"}]}' auth
  case_call C20 POST /admin/cloud/provider-models '{"provider":"parity-prov","action":"enable","model":"stub-model-b"}'
  case_call C21 POST /admin/cloud/provider-models '{"provider":"parity-prov","action":"disable","model":"stub-model-b"}'
  FP2="$(learn_fp)"
  case_call C18B POST /admin/cloud/provider-update "{\"name\":\"parity-prov\",\"expected_config_fingerprint\":\"$FP2\",\"timeout\":602}"
  FP3="$(learn_fp)"
  case_call C25 DELETE /admin/cloud/providers "{\"name\":\"parity-prov-2\",\"expected_config_fingerprint\":\"$FP3\"}"
  case_call C18 POST /admin/cloud/provider-update "{\"name\":\"parity-prov\",\"expected_config_fingerprint\":\"0000000000000000\",\"api_key\":\"sk-parity-up-CHANGED\",\"timeout\":603}"
  case_call C24 GET  "/api/requests?limit=5"

  # 停实例（stop 收敛再快照，确保落盘终态）
  node "$KEYFILE" stop --root "$ROOT" >/dev/null 2>&1 || true
  sleep 1
  pkill -f "p03-parity-stub.py --port $US_PORT" 2>/dev/null || true
  [ "$ENGINE" = 1 ] && pkill -f "stub-engine.py --port $ENG_PORT" 2>/dev/null || true
  pkill -f "atlasfabric_gateway --root $ROOT" 2>/dev/null || true
  sleep 0.5

  # 副作用快照：root 全文件（排除日志/pid/套接字残件），JSON/text 归一后哈希
  ( cd "$ROOT" && find . -type f \
      ! -name '*.log' ! -name '*.pid' ! -name '*.sock' -print | sort ) |
  while read -r f; do
    h="$(python3 "$SCRIPT_DIR/p03-parity-compare.py" --hash "$ROOT/$f" 2>/dev/null || echo SKIP)"
    [ "$h" = "SKIP" ] && continue
    printf '%s %s\n' "$h" "${f#./}"
    mkdir -p "$RUN/root/$(dirname "$f")"
    cp "$ROOT/$f" "$RUN/root/$f"
  done > "$RUN/root-files.txt"
  echo "run-$TAG done ($(ls "$RUN/cases" | grep -c status) cases)"
}

# ── 自证：同树双跑全同 → 探针必红 → 还原复跑全同 ─────────────────────────
if [ "$SELFPROOF" = 1 ]; then
  [ "$TGZ_A" = "$TGZ_B" ] || { echo "selfproof 需两参同一 tgz" >&2; exit 2; }
  run_one A "$TGZ_A"
  run_one B "$TGZ_B"
  if python3 "$SCRIPT_DIR/p03-parity-compare.py" "$WORK/run-A" "$WORK/run-B"; then
    echo "SELFPROOF twin PASS"
  else
    echo "FATAL: 同树双跑出现差异——harness 自身抖动，不得用于对拍" >&2; exit 3
  fi
  # 探针轮：runtime 级注入（root/runtime 执行副本），复跑 B 须检出
  PROBE=1
  run_one B "$TGZ_B" reuse
  PROBE=0
  if python3 "$SCRIPT_DIR/p03-parity-compare.py" "$WORK/run-A" "$WORK/run-B" >/dev/null 2>&1; then
    echo "FATAL: 探针未检出——比对器无效" >&2; exit 4
  fi
  echo "SELFPROOF probe RED（检出探针差异=比对有效）"
  # 还原复跑（无探针；重解包丢弃探针补丁——reuse 会残留补丁，R8 教训）
  run_one B "$TGZ_B"
  python3 "$SCRIPT_DIR/p03-parity-compare.py" "$WORK/run-A" "$WORK/run-B"
  echo "SELFPROOF PASS（twin 同/探针红/还原同）"
  exit 0
fi

run_one A "$TGZ_A"
run_one B "$TGZ_B"
python3 "$SCRIPT_DIR/p03-parity-compare.py" "$WORK/run-A" "$WORK/run-B"
