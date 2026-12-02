import { createRoot } from "react-dom/client";
import { useEffect, useState } from "react";
import { StatusPanel } from "../features/status/StatusPanel";
import "../features/status/status.css";

/* P2 槽位9 — status-main 裸岛入口：挂载点 #af-island-status-main（InferFabric
 * ISLANDS["status-main"] = {bare:true, bundle:"status", js_suppressed:["overview"]}
 * ——第二个裸岛：section#tab-overview 壳在 fragment 内保留，岛 div 置于其中；
 * 包裹形态（view-sub 需 .on / tab-content 需 .active 的重复壳）不可用，同
 * models-main 配方）。legacy overview.js（884 行）退场（js_suppressed），其
 * 双触发器由本入口接管：
 * 1) window.tabRenderers['tab-overview']（router 进视图/头部刷新）→ refreshSeq
 *    自增（快照重读 + 异常/警告 TTL 重查）；
 * 2) store.on('tab_active')：isGroupActive('tab-overview') 进/离 → active 翻转
 *    + activeSeq 自增（进入重取；离页不重取）。fallback 判据 tabId ===
 *    'tab-status'：store A2 起 tab_active 载荷 = 六区壳 id（tab-<view>），
 *    状态区壳 id 为 tab-status——legacy overview.js:735 的 fallback
 *    `tab === 'tab-overview'` 在 A2 后即成死判据，岛侧不同沿用。
 * 遥测带（#telemetryRail，shell 级全局元素）由面板 sync_meta 订阅无条件
 * 命令式刷新——不随本视图 active 门控（legacy renderRail 同款）。
 * store 无 off——岛与页面同生命周期，不退订。 */
function isStatusHash(): boolean {
  const h = window.location.hash;
  return !h || h === "#" || h === "#/" || h.startsWith("#/status");
}

function StatusIsland() {
  const [tab, setTab] = useState(() => ({ active: isStatusHash(), seq: 0, refresh: 0 }));
  useEffect(() => {
    const onRenderer = () => {
      setTab((s) => ({ active: true, seq: s.seq, refresh: s.refresh + 1 }));
    };
    window.tabRenderers = window.tabRenderers ?? {};
    const prev = window.tabRenderers["tab-overview"];
    window.tabRenderers["tab-overview"] = onRenderer;
    const onTabActive = (tabId: string) => {
      const on = typeof window.store?.isGroupActive === "function"
        ? window.store.isGroupActive("tab-overview")
        : tabId === "tab-status";
      setTab((s) => ({ active: on, seq: s.seq + 1, refresh: s.refresh }));
    };
    window.store?.on?.("tab_active", onTabActive);
    return () => {
      if (window.tabRenderers?.["tab-overview"] === onRenderer) {
        if (prev === undefined) delete window.tabRenderers["tab-overview"];
        else window.tabRenderers["tab-overview"] = prev;
      }
    };
  }, []);
  return <StatusPanel active={tab.active} activeSeq={tab.seq} refreshSeq={tab.refresh} />;
}

const mount = document.getElementById("af-island-status-main");
if (mount) {
  createRoot(mount).render(<StatusIsland />);
}
