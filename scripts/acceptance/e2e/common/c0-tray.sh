# 36. 托盘伴侣协议链（块12 O6 S5）：JSON 行协议端到端零桌面依赖
#     a) 无头静默跳过（R-O6-2）；b/c) helper 缺席降级链（helper 解析
#     None → linux gdbus 骨架回退——有 SNI watcher 的真桌面会真正注册
#     并常驻循环，故 watcher 在场时 SKIP 此两小步归手工验收；d) 在场
#     即坏 fail-visible rc 1；e) 在场可用——假 helper 读状态行断言线形
#     （v1/state/三态/只读菜单三项=A08 分型钉）后回 quit_tray，对真实
#     运行态网关全链 rc 0；f) open 经 BROWSER=/bin/true 消费 URL。
# 36a-c 已拆至 linux/z1-tray-linux.sh（#121 平台分层——36a=linux 无头语义/
#     36b-c=gdbus 降级链）；本套件保留平台无关的 d) 在场即坏 e) 协议链 f) open。
TH36="$T/th36"
mkdir -p "$TH36"
GATEWAY_BIN="$T/prefix/bin/atlasfabric"

printf '#!/bin/sh\nexit 1\n' > "$TH36/broken-helper"
chmod +x "$TH36/broken-helper"
ERR36D="$(env ATLASFABRIC_TRAY_HELPER="$TH36/broken-helper" DISPLAY=:1 \
  "$GATEWAY_BIN" tray --root "$GW_ROOT" --port "$GW_PORT" 2>&1 >/dev/null)" \
  && fail_exit "36d 在场即坏 helper 应 fail-visible rc 1"
echo "$ERR36D" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{
  const j=JSON.parse(s.trim().split('\n').pop());
  if(j.error!=='tray_unavailable')process.exit(1);
})" || fail_exit "36d fail-visible 应 stderr JSON tray_unavailable"
pass "36d tray helper 在场即坏 → fail-visible rc 1（stderr JSON）"

# 36e helper 在场可用：读首行状态断言线形 → 回 quit_tray → 对真实网关全链 0
cat > "$TH36/fake-helper" <<'SH36E'
#!/bin/sh
# 假助手：读首行状态 → node 断言线形 → 侧录留证 → 回 quit_tray 事件行
# （sidecar 路径经 FAKE_TRAY_SIDECAR 环境变量——tray CLI 无位参面）
sidecar="$FAKE_TRAY_SIDECAR"
IFS= read -r line
printf '%s\n' "$line" >> "$sidecar"
printf '%s' "$line" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{
  const j=JSON.parse(s);
  if(j.v!==1||j.type!=='state')process.exit(1);
  if(!['running','degraded','stopped'].includes(j.state))process.exit(2);
  if(j.owned!==false)process.exit(3);           // 独立 tray 只读分型
  if(!Array.isArray(j.menu)||j.menu.length!==3)process.exit(4); // A08：三项只读
  if(!j.menu.every(m=>m.id&&m.label&&m.action))process.exit(5);
})" || exit 9
printf '{"v":1,"type":"event","action":"quit_tray"}\n'
# 退出托盘动作后仍读尽 stdin（Python 侧关管道 → 本进程 EOF 退出）
cat > /dev/null
SH36E
chmod +x "$TH36/fake-helper"
SC36="$TH36/sidecar.jsonl"
env -u WAYLAND_DISPLAY ATLASFABRIC_TRAY_HELPER="$TH36/fake-helper" \
  FAKE_TRAY_SIDECAR="$SC36" DISPLAY=:1 \
  "$GATEWAY_BIN" tray --root "$GW_ROOT" --port "$GW_PORT" \
  > /dev/null 2>&1 || fail_exit "36e 协议链全链应 rc 0"
[ -s "$SC36" ] || fail_exit "36e 侧录应含状态行"
grep -q '"type":"state"' "$SC36" || fail_exit "36e 侧录应为状态推送行"
pass "36e tray 协议链端到端（真实网关状态 → JSON 行 → quit_tray 干净退出；只读菜单三项=A08 分型钉）"

# 36f open：BROWSER=/bin/true 消费 URL（无头 CI 零副作用）
env -u DISPLAY -u WAYLAND_DISPLAY BROWSER=/bin/true "$GATEWAY_BIN" open \
  --root "$GW_ROOT" --port "$GW_PORT" > /dev/null 2>&1 \
  || fail_exit "36f open 应 rc 0（BROWSER=/bin/true）"
pass "36f open 打开控制台 URL（BROWSER 覆盖零副作用）"

# 36g 启动器 buildStartArgs 旗标透传单元断言（lib.cjs 直接 require；npm prefix 安装
# 下 GATEWAY_BIN 是符号链接，lib.cjs 须经 realpath 定位到真实包 bin/ 旁）
# 语义（托盘缺省开启）：不带旗标=携 --tray；tray:false（start --no-tray）=不携。
# 溯源：Bug A（M1 0.1.24 实证）曾丢 --tray 旗标致 owned 托盘不可达。
LIB36G="$(node -e 'const fs=require("fs"),p=require("path");console.log(p.join(p.dirname(fs.realpathSync(process.argv[1])),"lib.cjs"))' "$GATEWAY_BIN")"
node -e '
const { buildStartArgs } = require(process.argv[1]);
const byDefault = buildStartArgs({ root: "/tmp/r", host: "127.0.0.1", port: 9200, console: "/c.html" });
if (!byDefault.includes("--tray")) { console.error("缺省应携 --tray: " + byDefault.join(" ")); process.exit(1); }
const withTray = buildStartArgs({ root: "/tmp/r", host: "127.0.0.1", port: 9200, tray: true });
if (!withTray.includes("--tray")) { console.error("tray:true 应携 --tray: " + withTray.join(" ")); process.exit(1); }
const noTray = buildStartArgs({ root: "/tmp/r", host: "127.0.0.1", port: 9200, tray: false });
if (noTray.includes("--tray")) { console.error("--no-tray 不得携带 --tray"); process.exit(1); }
' "$LIB36G" || fail_exit "36g buildStartArgs tray 透传"
pass "36g 启动器 buildStartArgs 托盘旗标（缺省开启，tray:false 不携——Bug A 修正钉）"

# 36h 启动器端到端（子进程 argv，ps 实证）：start 缺省与 start --tray 均携旗标；
# start --no-tray 不携（无头环境下 DISPLAY 已清，托盘伴侣自检跳过，网关照常起）。
TH36H="$T/r36h"
cleanup_36h() { "$GATEWAY_BIN" stop --root "$TH36H" >/dev/null 2>&1 || true; \
  pkill -f "atlasfabric_gateway --root $TH36H" 2>/dev/null || true; rm -rf "$TH36H"; }
for FORM36H in "default:" "tray:--tray" "no-tray:--no-tray"; do
  NAME36H="${FORM36H%%:*}"; FLAG36H="${FORM36H#*:}"
  OUT36H="$(env -u DISPLAY -u WAYLAND_DISPLAY "$GATEWAY_BIN" start --root "$TH36H" --port 9193 $FLAG36H)" \
    || { cleanup_36h; fail_exit "36h start（${NAME36H}）应 rc 0"; }
  PID36H="$(printf '%s' "$OUT36H" | node -pe 'JSON.parse(require("fs").readFileSync(0, "utf8")).pid')"
  ARGS36H="$(ps -o args= -p "$PID36H")"
  if [ "$NAME36H" = "no-tray" ]; then
    if printf '%s' "$ARGS36H" | grep -q -- '--tray'; then
      cleanup_36h; fail_exit "36h start --no-tray 网关子进程不得携 --tray"
    fi
  else
    if ! printf '%s' "$ARGS36H" | grep -q -- '--tray'; then
      cleanup_36h; fail_exit "36h start（${NAME36H}）网关子进程 argv 未携 --tray"
    fi
  fi
  pass "36h launcher start（${NAME36H}）端到端（子进程 argv 托盘旗标${NAME36H:+ }符合预期）"
  cleanup_36h
done

