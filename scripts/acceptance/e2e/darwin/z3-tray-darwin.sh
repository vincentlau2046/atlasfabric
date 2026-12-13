# 36-darwin：托盘 darwin 侧语义（#121 平台分层；评审 F4——原单体 36a/36b 在
# darwin 也实跑，分层后由本套件承接等价覆盖）：
# ① helper 缺席（ATLASFABRIC_TRAY_HELPER 指向缺席制品）→ darwin 降级 no-op
#    rc 0 + 降级 JSON（R-O6-5/N-O6-4 条件 4；0.1.25 修复后的 darwin 放行链）
# ② 无头门 darwin 豁免：unset DISPLAY 直跑不静默跳过（0.1.25 #115 语义钉——
#    Aqua 恒不设 DISPLAY；与 linux 36a 的「无头静默跳过」互为反例对）
OUT="$(env -u DISPLAY -u WAYLAND_DISPLAY ATLASFABRIC_TRAY_HELPER=/nonexistent/af-tray-helper \
  "$GATEWAY_BIN" tray --root "$GW_ROOT" --port "$GW_PORT" 2>&1)" \
  || fail_exit "36-darwin helper 缺席应降级 rc 0"
echo "$OUT" | grep -q "降级" || fail_exit "36-darwin 应输出降级 JSON（实得: ${OUT}）"
pass "36-darwin helper 缺席 → 降级 no-op rc 0（darwin 门豁免语义在链）"
