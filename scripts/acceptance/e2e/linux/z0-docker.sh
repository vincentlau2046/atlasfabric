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
      -d "{\"pack_id\":\"llm.stub-docker\",\"image_override\":\"af-synthetic/stub-engine:e2e-$RUN_TOKEN\"}" | PACKS_JQ "j=>[j.pack_id,j.status].join(' ')")"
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
    expect_eq "$SPEC34" "docker af-synthetic/stub-engine:e2e-$RUN_TOKEN never" "34 桥写 docker spec 缺项"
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
      -t "af-synthetic/stub-engine:e2e-$RUN_TOKEN" "$CTX34" >/dev/null \
      || fail_exit "34 合成镜像构建失败（BASE=${BASE_IMG}）"
    START34="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/engines/llm.stub-docker/start" \
      | PACKS_JQ "j=>[j.status,String(j.container_id||'').length>0].join(' ')")"
    expect_eq "$START34" "started true" "34 容器启动缺项"
    CTN34="$(docker ps --filter "name=^af-llm.stub-docker$" --format '{{.Names}}')"
    expect_eq "$CTN34" "af-llm.stub-docker" "34 自有容器名缺项（af-<id> 红线）"
    # Q01 D7（F12）：本轮容器 ID 登记——trap 按 ID 清，不按固定名扫他轮
    docker ps --filter "name=^af-llm.stub-docker$" --format '{{.ID}}' >> "$T/.containers"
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
    pass "34 docker 容器引擎全链（安装 override→桥写 spec→start→数据面→stop→卸载；镜像本地合成不外拉，BASE=${BASE_IMG}）"
  fi
fi

