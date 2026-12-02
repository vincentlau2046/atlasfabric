import { createRoot } from "react-dom/client";
import { useEffect, useState } from "react";
import { UsagePanel } from "../features/usage/UsagePanel";
import "../features/usage/usage.css";

/* P2 槽位6 — usage 岛入口：挂载点 #af-island-usage（InferFabric island 接缝
 * 注入；首个 view 级岛——无 data-sub，根节 tab-content，哈希 #/usage，组键
 * tab-monitor.usage，ISLANDS 注册 js_suppressed=["usage"]，monitor.js 保留
 * 在役承载 data-claim 委托与 iff-agents-changed 派发）。
 *
 * legacy 双触发器接管（settings 岛同款配方，无 status 重取——面板自取数）：
 * 1) router 进视图 / 头部刷新 → window.tabRenderers['tab-monitor.usage']
 *    （legacy = fetchAll if active）→ 岛侧 seq 自增（面板 [activeSeq] 效应重取）；
 * 2) store.on('tab_active')：进入（isGroupActive('tab-monitor.usage')）→
 *    active + seq 自增（重取）；切离 → active=false + seq 自增（不重取）。
 * legacy store 无 off——岛与页面同生命周期，不退订。 */

function UsageIsland() {
  const [tab, setTab] = useState(() => ({
    active: window.location.hash.startsWith("#/usage"),
    seq: 0,
  }));
  useEffect(() => {
    const onRenderer = () => {
      setTab((s) => ({ active: true, seq: s.seq + 1 }));
    };
    window.tabRenderers = window.tabRenderers ?? {};
    const prev = window.tabRenderers["tab-monitor.usage"];
    window.tabRenderers["tab-monitor.usage"] = onRenderer;
    const onTabActive = (tabId: string) => {
      const on = typeof window.store?.isGroupActive === "function"
        ? window.store.isGroupActive("tab-monitor.usage")
        : tabId === "tab-usage";
      setTab((s) => ({ active: on, seq: s.seq + 1 }));
    };
    window.store?.on?.("tab_active", onTabActive);
    return () => {
      if (window.tabRenderers?.["tab-monitor.usage"] === onRenderer) {
        if (prev === undefined) delete window.tabRenderers["tab-monitor.usage"];
        else window.tabRenderers["tab-monitor.usage"] = prev;
      }
    };
  }, []);
  return <UsagePanel active={tab.active} activeSeq={tab.seq} />;
}

const mount = document.getElementById("af-island-usage");
if (mount) {
  createRoot(mount).render(<UsageIsland />);
}
