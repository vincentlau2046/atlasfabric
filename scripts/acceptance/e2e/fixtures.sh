#!/usr/bin/env bash
# e2e 公共 fixtures（#121 平台分层：编排器在套件前 source——父壳层，非断言面）。
# 全程隔离：mktemp 临时 HOME/prefix/root；端口 9185（网关）/9186（桩上游）。
# 哨兵：IFF_STATE_DIR/MACFABRIC_STATE_DIR 导出但断言不落盘（旧环境变量不参与）。
# 套件在子壳中跑（set -e 隔离）——跨壳状态经 $T 过墙：GW_ROOT（.gwroot）、
# 桩 PID（.pids，trap 统一收割）。

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[1]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
# 块6 T3（F-4①）：缺省 TGZ 版本随 packages/product/package.json 动态取。
TGZ="${1:-${E2E_TGZ:-$ROOT_DIR/.product-cache/atlaswork-atlasfabric-$(node -p "require('$ROOT_DIR/packages/product/package.json').version").tgz}}"
GW_PORT=9185
STUB_PORT=9186
PF_PORT=9190   # 块4 步 30：池首选桩（模式可注入）
FO_PORT=9191   # 块4 步 30：池次选桩
DUAL_PORT=9192 # 块7 O1 步 32：/pool 路径入口桩（S4 双入口冒烟）
RL_PORT=9193   # 块10 O4 步 35：限流响应头桩（ratelimit 模式）
OAUTH_PORT=""  # 步 35：合成 OAuth 桩实际端口（随机端口 stdout 取；套件内赋值）
export TGZ GW_PORT STUB_PORT PF_PORT FO_PORT DUAL_PORT RL_PORT OAUTH_PORT

# M1（#124 Mac 复验）：此处先于 lib.sh source（lib source 时即需 ${T}），
# 不可用 lib 的 fatal_exit——行为对齐（FATAL+exit 2），不等账本面。
[ -f "$TGZ" ] || { echo "FATAL: tarball 不存在: $TGZ" >&2; exit 2; }

T="$(mktemp -d)"
export T
mkdir -p "$T/.ledger"
echo "== e2e root: $T"
echo "== tarball: $TGZ"

# 兜底清理（父壳 trap；套件子壳设的桩 PID 经 $T/.pids 过墙，GW_ROOT 经 .gwroot）。
# 不影响任何其他实例：一律按本次临时 root/端口特征匹配。
trap 'if [ -f "$T/.gwroot" ]; then GW_ROOT="$(cat "$T/.gwroot")"; "$T/prefix/bin/atlasfabric" stop --root "$GW_ROOT" >/dev/null 2>&1 || true; pkill -f "atlasfabric_gateway --root $GW_ROOT" 2>/dev/null || true; fi
      if [ -f "$T/.pids" ]; then while read -r _pid; do kill "$_pid" 2>/dev/null || true; done < "$T/.pids"; fi
      pkill -f "stub-upstream.py --port $STUB_PORT" 2>/dev/null || true
      pkill -f "stub-upstream.py --port $PF_PORT" 2>/dev/null || true
      pkill -f "stub-upstream.py --port $FO_PORT" 2>/dev/null || true
      pkill -f "stub-upstream.py --port $DUAL_PORT" 2>/dev/null || true
      pkill -f "$T/home.*atlasfabric_gateway._stub_engine" 2>/dev/null || true
      if command -v docker >/dev/null 2>&1; then
        docker rm -f af-llm.stub-docker >/dev/null 2>&1 || true
        docker rmi -f af-synthetic/stub-engine:0.1.20 >/dev/null 2>&1 || true
      fi
      [ -n "${E2E_KEEP_T:-}" ] || rm -rf "$T"' EXIT
