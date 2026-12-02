import { createRoot } from "react-dom/client";
import { useEffect, useState } from "react";
import { RequestsPanel } from "../features/requests/RequestsPanel";
import "../features/requests/requests.css";

/* P2 槽位7 — requests-main 岛入口：挂载点 #af-island-requests-main（InferFabric
 * ISLANDS["requests-main"] = {sub:"main", bundle:"requests", js_suppressed:
 * ["requests"]}——bundle 复用 requests 资源名，mount id 独立；嵌套
 * section-island 于 tab-requests 壳内（槽位1 anomaly 同款嵌套配方），switches
 * 子页留 legacy 不入岛）。哈希 #/requests（#/requests/switches|anomalies 子页
 * 非本岛）。
 *
 * legacy 双触发器接管（面板自管 route_params / local_models / parseHash 深链）：
 * 1) window.tabRenderers['tab-monitor.log']（router 进视图/头部刷新，legacy =
 *    fetchPage(true) if active）→ refreshSeq 自增（面板强制重取，绕 loadedKey）；
 * 2) store.on('tab_active')：isGroupActive('tab-monitor.log') 进/离 →
 *    active + seq 自增（进：syncVisibility——异常环刷新 + Live 门 + 取数去重；
 *    离：停 Live 不取）。
 * legacy store 无 off——岛与页面同生命周期，不退订。 */

function isRequestsMainHash(): boolean {
  const h = window.location.hash;
  if (!h.startsWith("#/requests")) return false;
  const rest = h.slice("#/requests".length);
  // "#/requests" / "#/requests?…" → 本岛；"/switches" / "/anomalies" → 子页非本岛
  return !(rest.startsWith("/switches") || rest.startsWith("/anomalies"));
}

function RequestsIsland() {
  const [tab, setTab] = useState(() => ({ active: isRequestsMainHash(), seq: 0, refresh: 0 }));
  useEffect(() => {
    const onRenderer = () => {
      setTab((s) => ({ active: true, seq: s.seq, refresh: s.refresh + 1 }));
    };
    window.tabRenderers = window.tabRenderers ?? {};
    const prev = window.tabRenderers["tab-monitor.log"];
    window.tabRenderers["tab-monitor.log"] = onRenderer;
    const onTabActive = (tabId: string) => {
      const on = typeof window.store?.isGroupActive === "function"
        ? window.store.isGroupActive("tab-monitor.log")
        : tabId === "tab-monitor.log";
      setTab((s) => ({ active: on, seq: s.seq + 1, refresh: s.refresh }));
    };
    window.store?.on?.("tab_active", onTabActive);
    return () => {
      if (window.tabRenderers?.["tab-monitor.log"] === onRenderer) {
        if (prev === undefined) delete window.tabRenderers["tab-monitor.log"];
        else window.tabRenderers["tab-monitor.log"] = prev;
      }
    };
  }, []);
  return <RequestsPanel active={tab.active} activeSeq={tab.seq} refreshSeq={tab.refresh} />;
}

const mount = document.getElementById("af-island-requests-main");
if (mount) {
  createRoot(mount).render(<RequestsIsland />);
}
