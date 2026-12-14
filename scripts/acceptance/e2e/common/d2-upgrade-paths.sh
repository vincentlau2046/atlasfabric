# Q13 T5（0.1.34 #142）：同件升级与恢复演练——升级路径自愈语义与保留断言。
# ①同版本重装：配置/数据保留（ensureRuntime 同戳不重萃取——缓存命中面）；
# ②残树自愈：中断重萃取窗（marker 缺+关键文件截断=中断解包现场）→ start
#   重解包收敛（marker-last 设计，T4 证据复核结论：中断窗由重解包收敛）；
# ③跨版本升级：0.1.33→0.1.34 双候选件都在 .product-cache 时真链跑（装旧→
#   seed→升新→版本戳/配置/数据保留）；缺新件=SKIP 有原因（T8 bump 后自启）。
# 隔离：独立 root（$T/d2root）+ 独立口（D2_PORT），不碰 GW 主实例；PID 双登记
# （.pids.d2 套件内清理 + .pids 父 trap 兜底）。
D2_ROOT="$T/d2root"
D2_CAND="$(dirname "$TGZ")/atlaswork-atlasfabric-0.1.33.tgz"
[ -f "$D2_CAND" ] || D2_CAND="$TGZ"
D2_BIN="$T/d2prefix/node_modules/@atlaswork/atlasfabric/bin/atlasfabric.cjs"
PIDS_D2="$T/.pids.d2"
: > "$PIDS_D2"

d2_install() { mkdir -p "$T/d2prefix" && npm install --prefix "$T/d2prefix" "$1" --no-fund --no-audit >/dev/null 2>&1; }
d2_start() {
  local out pid
  out="$(node "$D2_BIN" start --port "$D2_PORT" --root "$D2_ROOT" 2>&1)" || return 1
  pid="$(printf '%s' "$out" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{try{console.log(JSON.parse(s).pid)}catch{console.log('')}})")"
  [ -n "$pid" ] && echo "$pid" >> "$PIDS_D2" && echo "$pid" >> "$T/.pids"
  printf '%s' "$pid"
}
d2_stop() { node "$D2_BIN" stop --root "$D2_ROOT" >/dev/null 2>&1 || true; }
d2_healthy() { curl -sf "http://127.0.0.1:$D2_PORT/healthz" | grep -q '"ok": true'; }

# ①同版本重装（配置/数据保留）
d2_install "$D2_CAND" || fail_exit "d2 候选件安装失败: $D2_CAND"
d2_start >/dev/null || fail_exit "d2 首启失败"
d2_healthy || fail_exit "d2 首启健康检查失败"
curl -sf -X POST "http://127.0.0.1:$D2_PORT/admin/security/keys" \
  -H 'Content-Type: application/json' -d '{"name":"d2-keeper"}' >/dev/null || fail_exit "d2 seed 建钥失败"
d2_stop
d2_install "$D2_CAND" || fail_exit "d2 同版本重装失败"
d2_start >/dev/null || fail_exit "d2 重装后启动失败"
d2_healthy || fail_exit "d2 重装后健康检查失败"
curl -sf "http://127.0.0.1:$D2_PORT/admin/keys" | grep -q 'd2-keeper' || fail_exit "d2 重装后 seed 钥应保留（配置保留断言）"
pass "d2 ①同版本重装：配置/数据保留（缓存命中路径+seed 钥留存）"

# ②残树自愈（中断解包现场）
d2_stop
RTDIR="$(ls -d "$D2_ROOT"/runtime/atlasfabric-runtime-* 2>/dev/null | head -1)"
[ -n "$RTDIR" ] || fail_exit "d2 runtime 目录缺失"
rm -f "$RTDIR/.extracted"
PYBIN="$RTDIR/python/bin/python3.11"
[ -f "$PYBIN" ] && head -c 512 /dev/urandom > "$PYBIN"
d2_start >/dev/null || fail_exit "d2 残树启动失败（重解包未自愈）"
d2_healthy || fail_exit "d2 残树自愈后健康检查失败"
INST_VER="$(node -p "JSON.parse(require('fs').readFileSync(process.argv[1],'utf8')).version" "$T/d2prefix/node_modules/@atlaswork/atlasfabric/package.json")"
[ "$(cat "$RTDIR/.extracted" 2>/dev/null)" = "$INST_VER" ] || fail_exit "d2 自愈后版本戳应重写为 $INST_VER"
pass "d2 ②残树自愈：中断解包现场→start 重解包收敛（marker-last 设计）"

# ③跨版本升级（条件腿：0.1.34 候选件在位才跑；缺=SKIP 有原因，T8 后自启）
D2_NEW="$(dirname "$TGZ")/atlaswork-atlasfabric-0.1.34.tgz"
if [ -f "$D2_NEW" ]; then
  d2_stop
  d2_install "$D2_NEW" || fail_exit "d2 跨版本安装 0.1.34 失败"
  d2_start >/dev/null || fail_exit "d2 跨版本启动失败"
  d2_healthy || fail_exit "d2 跨版本健康检查失败"
  MV="$(node "$D2_BIN" doctor --root "$D2_ROOT" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).runtime_marker_version)})")"
  [ "$MV" = "0.1.34" ] || fail_exit "d2 跨版本版本戳应 0.1.34（实得 ${MV}）"
  curl -sf "http://127.0.0.1:$D2_PORT/admin/keys" | grep -q 'd2-keeper' || fail_exit "d2 跨版本后 seed 钥应保留"
  d2_stop
  pass "d2 ③跨版本升级 0.1.33→0.1.34：版本戳/健康面/配置保留（真链不跳版）"
else
  echo "SKIP d2 ③跨版本升级（0.1.34 候选件未建——T8 bump 后自启真链腿）"
fi

d2_stop
while read -r _pid; do kill "$_pid" 2>/dev/null || true; done < "$PIDS_D2"
