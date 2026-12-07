#!/usr/bin/env bash
# 0.1.10 Task 5：stub 容器引擎全生命周期隔离验收（真 docker）。
# 链路：start → healthy → 路由 200 → stop → 账本清空 → 端口释放。
# docker / daemon 不可用时 SKIP 并如实标注（不伪造 PASS；终态标记独立于 PASS）。
# 用法：bash scripts/acceptance/docker-engine.sh [PYTHON]
#   PYTHON 默认 python3；需可 import 网关依赖（aiohttp 等，仓内 _deps 已 vendor）。
# 隔离：mktemp 临时 root，网关 127.0.0.1:9187，容器宿主端口 9188；零实例配置；
#       引擎 id 带运行期随机后缀，容器清理由账本内完整 CID 驱动（绝不按名字/通配）。
# 终审 C2/I2/I7 加固：双端口预检、账本 CID 归属断言、loopback 发布逐字断言、SKIP 独立终态。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
GATEWAY_DIR="$REPO_DIR/packages/product/gateway"
PY="${1:-${PYTHON:-python3}}"
GW_PORT=9187
ENG_PORT=9188
IMAGE="python:3-alpine"
EID="d1-$RANDOM$RANDOM"
GW_PID=""
T=""

pass() { echo "PASS: $*"; }
fail_exit() { echo "FAIL: $*" >&2; exit 1; }

# ---- docker 守门：缺失/守护进程挂 → SKIP（如实标注，非 PASS） ----
if ! command -v docker >/dev/null 2>&1; then
  echo "SKIP: docker CLI 不可用——容器引擎验收未执行（不伪造 PASS）"
  echo "DOCKER-ENGINE SKIP"
  exit 0
fi
if ! docker info >/dev/null 2>&1; then
  echo "SKIP: docker daemon 不可达——容器引擎验收未执行（不伪造 PASS）"
  echo "DOCKER-ENGINE SKIP"
  exit 0
fi

command -v "$PY" >/dev/null 2>&1 || fail_exit "python 不可用: $PY"
"$PY" -c "import sys; sys.path.insert(0, '$GATEWAY_DIR'); import atlasfabric_gateway" \
  2>/dev/null || fail_exit "$PY 无法 import 网关包（依赖缺失？）"

# ---- 端口预检：任一被占（含本脚本自身的上一轮残留）直接 FAIL，不与既有进程争抢 ----
lsof -ti "tcp:$GW_PORT" -sTCP:LISTEN >/dev/null 2>&1 \
  && fail_exit "网关端口 $GW_PORT 已被占用"
lsof -ti "tcp:$ENG_PORT" -sTCP:LISTEN >/dev/null 2>&1 \
  && fail_exit "引擎宿主端口 $ENG_PORT 已被占用"

T="$(mktemp -d)"
AFROOT="$T/afroot"
LEDGER="$AFROOT/data/engines-state.json"

# ---- 清理：容器只按账本内完整 CID 移除；账本缺失/为空则不碰任何容器 ----
cleanup() {
  kill "$GW_PID" 2>/dev/null || true
  if [ -n "$T" ] && [ -f "$LEDGER" ]; then
    CID="$("$PY" -c "import json;rows=json.load(open('$LEDGER'))['engines'];print(rows.get('$EID',{}).get('container_id',''))" 2>/dev/null || true)"
    if [ -n "$CID" ]; then
      docker rm -f "$CID" >/dev/null 2>&1 || true
    fi
  fi
  [ -n "$T" ] && rm -rf "$T"
  return 0
}
trap cleanup EXIT

echo "== docker-engine acceptance root: $T (engine id: $EID)"

# ---- 隔离网关（repo 树直启，仅 loopback） ----
export PYTHONDONTWRITEBYTECODE=1
"$PY" - "$AFROOT" <<PY >/dev/null 2>&1 &
import sys
sys.path.insert(0, "$GATEWAY_DIR")
from pathlib import Path
from atlasfabric_gateway import config
from atlasfabric_gateway import server as server_mod
root = Path(sys.argv[1])
config.load_root(root)
srv = server_mod.make_server(root, "127.0.0.1", $GW_PORT, "docker-e2e-token", None)
srv.serve_forever()
PY
GW_PID=$!
for _ in $(seq 1 50); do
  curl -sf "http://127.0.0.1:$GW_PORT/healthz" >/dev/null 2>&1 && break
  sleep 0.2
done
curl -sf "http://127.0.0.1:$GW_PORT/healthz" >/dev/null || fail_exit "网关未就绪"
pass "1 隔离网关就绪 :$GW_PORT"

# ---- 配置：访问密钥（合成哑值） ----
curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/keys" \
  -H 'Content-Type: application/json' \
  -d '{"expected_revision":0,"keys":[{"id":"e2e","key":"sk-docker-e2e-000000000000"}]}' \
  | grep -q '"revision": 1\|"revision":1' || fail_exit "keys PUT 异常"
AUTH="Authorization: Bearer sk-docker-e2e-000000000000"

# ---- 引擎 spec：容器形态（容器内 8080 全协议 200 应答器） ----
BODY="$("$PY" - <<'PYEOF'
import json
code = (
    "import sys\n"
    "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
    "class H(BaseHTTPRequestHandler):\n"
    "    def _ok(self):\n"
    "        n = int(self.headers.get('Content-Length') or 0)\n"
    "        if n: self.rfile.read(n)\n"
    "        body = b'{}'\n"
    "        self.send_response(200)\n"
    "        self.send_header('Content-Type', 'application/json')\n"
    "        self.send_header('Content-Length', str(len(body)))\n"
    "        self.end_headers()\n"
    "        self.wfile.write(body)\n"
    "    do_GET = _ok\n"
    "    do_POST = _ok\n"
    "    def log_message(self, *a): pass\n"
    "HTTPServer(('0.0.0.0', 8080), H).serve_forever()\n"
)
spec = {"type": "docker-e2e", "models": ["docker-e2e-model"], "port": 9188,
        "gpu_role": "none",
        "launch": {"runtime": "docker", "image": "python:3-alpine",
                   "container_port": 8080,
                   "args": ["python3", "-c", code],
                   "docker_args": ["--rm"]},
        "ready_timeout": 120}
print(json.dumps({"expected_revision": 0, "engines": {"__EID__": spec}}))
PYEOF
)"
BODY="${BODY/__EID__/$EID}"
curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/engines" \
  -H 'Content-Type: application/json' -d "$BODY" \
  | grep -q '"revision": 1\|"revision":1' || fail_exit "docker 引擎 spec PUT 被拒"
pass "2 docker 形态 spec 受理（revision 1）"

# ---- start → healthy → owned；容器身份与 loopback 发布逐字断言 ----
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/engines/$EID/start" \
  | grep -q '"status": "started"\|"status":"started"' || fail_exit "$EID start 异常"
OWN="$(curl -sf "http://127.0.0.1:$GW_PORT/api/engines" | "$PY" -c \
  "import sys,json;print(json.load(sys.stdin)['engines']['$EID']['ownership'])")"
[ "$OWN" = "owned" ] || fail_exit "启动后期望 owned，实得 $OWN"
curl -sf "http://127.0.0.1:$GW_PORT/api/engines" | grep -q '"health": "healthy"\|"health":"healthy"' \
  || fail_exit "启动后健康期望 healthy"

[ -f "$LEDGER" ] || fail_exit "账本文件缺失"
CID="$("$PY" -c "import json;print(json.load(open('$LEDGER'))['engines']['$EID']['container_id'])")"
echo "$CID" | grep -qE '^[0-9a-f]{64}$' || fail_exit "账本容器 CID 非完整 64 位十六进制: $CID"
[ "$(docker inspect -f '{{.State.Running}}' "$CID" 2>/dev/null)" = "true" ] \
  || fail_exit "账本 CID 容器未在运行"
[ "$(docker inspect -f '{{.Name}}' "$CID")" = "/af-$EID" ] \
  || fail_exit "账本 CID 容器名非 af-$EID"
docker inspect -f '{{index .Config.Labels "org.atlasfabric.launch"}}' "$CID" | grep -qE '^[0-9a-f-]{36}$' \
  || fail_exit "容器缺 org.atlasfabric.launch 标签（或非 uuid 形态）"
"$PY" - "$CID" <<'PYEOF' || fail_exit "端口发布非逐字 loopback 127.0.0.1:9188->8080"
import json, subprocess, sys
cid = sys.argv[1]
ports = json.loads(subprocess.check_output(
    ["docker", "inspect", "-f", "{{json .NetworkSettings.Ports}}", cid]))
expected = {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "9188"}]}
assert ports == expected, f"Ports 实得 {ports}"
PYEOF
pass "3 start → owned/healthy；账本 CID 容器在跑 + loopback 发布逐字匹配"

# ---- 路由 200（引擎直连） ----
CODE="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/v1/chat/completions" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"model":"docker-e2e-model","messages":[{"role":"user","content":"hi"}]}')"
[ "$CODE" = "200" ] || fail_exit "容器引擎路由期望 200，实得 $CODE"
pass "4 容器引擎推理路由 200"

# ---- stop → 账本清空 → 端口释放 → 容器移除（按账本 CID 验证） ----
curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/engines/$EID/stop" \
  | grep -q '"status": "stopped"\|"status":"stopped"' || fail_exit "$EID stop 异常"
OWN2="$(curl -sf "http://127.0.0.1:$GW_PORT/api/engines" | "$PY" -c \
  "import sys,json;print(json.load(sys.stdin)['engines']['$EID']['ownership'])")"
[ "$OWN2" = "stopped" ] || fail_exit "停止后期望 stopped，实得 $OWN2"
ROWS="$("$PY" -c "import json;print(json.load(open('$LEDGER'))['engines'])")"
[ "$ROWS" = "{}" ] || fail_exit "账本未清空: $ROWS"
sleep 1
lsof -ti "tcp:$ENG_PORT" -sTCP:LISTEN >/dev/null 2>&1 \
  && fail_exit "宿主端口 $ENG_PORT 未释放"
docker inspect "$CID" >/dev/null 2>&1 \
  && fail_exit "账本 CID 容器未移除（--rm 自动清理或 stop 清理失效）"
pass "5 stop → 账本清空 + 端口释放 + 容器移除（按账本 CID）"

echo "DOCKER-ENGINE PASS"
