# 36a 无头：无 DISPLAY/WAYLAND_DISPLAY → rc 0 零输出
OUT36A="$(env -u DISPLAY -u WAYLAND_DISPLAY "$GATEWAY_BIN" tray \
  --root "$GW_ROOT" --port "$GW_PORT" 2>&1)" || fail_exit "36a 无头 tray 应 rc 0"
[ -z "$OUT36A" ] || fail_exit "36a 无头 tray 应零输出（实得: ${OUT36A}）"
pass "36a tray 无头静默跳过（R-O6-2）"

WATCHER36="$(gdbus call --session --dest org.freedesktop.DBus --object-path \
  /org/freedesktop/DBus --method org.freedesktop.DBus.NameHasOwner \
  org.kde.StatusNotifierWatcher 2>/dev/null | grep -c '(true' || true)"
if ! command -v gdbus >/dev/null 2>&1; then
  # gdbus 缺席环境：降级链终点=fail-visible rc 1（S2 契约：gdbus 不在
  # PATH=托盘不可用如实报错，不静默假装成功）
  # 0.1.27：linux ELF 工件入树后「helper 缺席」不再能靠缺省解析达成——
  # 显式 ATLASFABRIC_TRAY_HELPER=/nonexistent 模拟缺席（36c 既有惯例）
  ERR36B="$(env -u WAYLAND_DISPLAY ATLASFABRIC_TRAY_HELPER=/nonexistent/af-tray-helper DISPLAY=:1 \
    "$GATEWAY_BIN" tray --root "$GW_ROOT" --port "$GW_PORT" 2>&1 >/dev/null)" \
    && fail_exit "36b gdbus 缺席应 fail-visible rc 1"
  echo "$ERR36B" | grep -q 'tray_unavailable' || fail_exit "36b 应报 tray_unavailable"
  pass "36b tray helper 缺席 + gdbus 缺席 → fail-visible rc 1（S2 契约）"
  echo "SKIP 36c 覆盖路径降级（与 36b 同链，gdbus 缺席环境已覆盖终点语义）"
elif [ "$WATCHER36" != "0" ]; then
  echo "SKIP 36b/36c helper 缺席降级链（真桌面 SNI watcher 在场——会真实注册常驻，归手工验收清单）"
else
  # 36b helper 缺席（0.1.27 起 ELF 入树——显式覆盖模拟缺席）→ gdbus 骨架回退静默 0
  OUT36B="$(env -u WAYLAND_DISPLAY ATLASFABRIC_TRAY_HELPER=/nonexistent/af-tray-helper DISPLAY=:1 "$GATEWAY_BIN" tray \
    --root "$GW_ROOT" --port "$GW_PORT" 2>&1)" || fail_exit "36b helper 缺席降级应 rc 0"
  [ -z "$OUT36B" ] || fail_exit "36b 降级链应静默（实得: ${OUT36B}）"
  pass "36b tray helper 缺席 → linux gdbus 骨架回退静默 0（无 watcher 环境）"
  # 36c 覆盖路径显式不存在 → 同一降级语义
  OUT36C="$(env -u WAYLAND_DISPLAY ATLASFABRIC_TRAY_HELPER=/nonexistent/af-tray-helper DISPLAY=:1 \
    "$GATEWAY_BIN" tray --root "$GW_ROOT" --port "$GW_PORT" 2>&1)" \
    || fail_exit "36c 覆盖路径不存在降级应 rc 0"
  [ -z "$OUT36C" ] || fail_exit "36c 降级链应静默（实得: ${OUT36C}）"
  pass "36c tray ATLASFABRIC_TRAY_HELPER 指向缺席制品 → 同一降级语义"
fi

