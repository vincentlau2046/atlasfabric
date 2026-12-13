# 1. SHA256 与装配输出一致（清单由 build-product.mjs 落盘：<tgz>.sha256）
EXPECT_SHA="$(cut -d' ' -f1 "$TGZ.sha256" 2>/dev/null || true)"
[ -n "$EXPECT_SHA" ] || fail_exit "缺 SHA256 清单: $TGZ.sha256（先跑 node scripts/build-product.mjs）"
SHA="$(sha256_file "$TGZ")"
expect_eq "$SHA" "$EXPECT_SHA" "tarball SHA256 不匹配"
pass "1 tarball sha256"

# 2. 隔离安装（临时 HOME + 临时 npm prefix；装不上即 FAIL）
export HOME="$T/home"
export npm_config_prefix="$T/prefix"
mkdir -p "$HOME"
npm install -g --no-audit --no-fund --offline "$TGZ" >/dev/null 2>&1 \
  || fail_exit "npm install -g 失败"
[ -x "$T/prefix/bin/atlasfabric" ] || fail_exit "安装后缺 atlasfabric 可执行"
pass "2 npm install -g"

# 3. 任意 CWD 启动（哨兵 env 先导出）
export IFF_STATE_DIR="$T/iff-sentinel"
export MACFABRIC_STATE_DIR="$T/macfab-sentinel"
export IFF_DATA_DIR="$T/iff-data-sentinel"
GW_ROOT="$T/home/.atlasfabric"
cd "$T"
echo "$GW_ROOT" > "$T/.gwroot"
START_JSON="$("$T/prefix/bin/atlasfabric" start --port $GW_PORT --root "$GW_ROOT")"
echo "$START_JSON" | grep -q "console_url" || fail_exit "start 未输出 console_url: $START_JSON"
curl -sf "http://127.0.0.1:$GW_PORT/healthz" | grep -q '"ok": true' || fail_exit "/healthz 非 200 ok"
curl -sf "http://127.0.0.1:$GW_PORT/" | grep -q 'id="root"' || fail_exit "GET / 未伺服单文件控制台（console_url 空头支票）"
pass "3 start + healthz + 控制台伺服（含运行时首启解包）"

# 4. 哨兵：旧系统环境变量不得落盘
[ ! -e "$T/iff-sentinel" ] || fail_exit "IFF_STATE_DIR 被使用（哨兵目录被创建）"
[ ! -e "$T/macfab-sentinel" ] || fail_exit "MACFABRIC_STATE_DIR 被使用"
[ ! -e "$T/iff-data-sentinel" ] || fail_exit "IFF_DATA_DIR 被使用"
[ -d "$GW_ROOT" ] || fail_exit "网关未使用指定 root"
pass "4 旧环境变量哨兵未触发"

# 5. 桩上游
python3 "$SCRIPT_DIR/stub-upstream.py" --port $STUB_PORT &
STUB_PID=$!
echo "$STUB_PID" >> "$T/.pids"
for _ in $(seq 1 50); do
  if curl -sf -o /dev/null "http://127.0.0.1:$STUB_PORT" 2>/dev/null; then break; fi
  sleep 0.1
done
pass "5 stub upstream :$STUB_PORT"

echo "DBG GW_ROOT=[${GW_ROOT:-UNSET}] exported=[]" "${GW_ROOT:+y}" >&2
declare -px 2>/dev/null | grep -c GW_ROOT >&2 || echo "DBG declare-px:0" >&2
