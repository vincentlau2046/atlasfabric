import { createRoot } from "react-dom/client";
import { useEffect, useState } from "react";
import { ModelsPanel } from "../features/models/ModelsPanel";
import "../features/models/models.css";

/* P2 槽位8 — models-main 裸岛入口：挂载点 #af-island-models-main（InferFabric
 * ISLANDS["models-main"] = {bare:true, bundle:"models", js_suppressed:["inference"]}
 * ——首个裸岛（meta.bare 无 section 包裹）：引擎区是常显内联内容，view-sub 需 .on、
 * tab-content 需 .active 的包裹形态都会让它不可见。legacy inference.js 退场
 * （js_suppressed），其双触发器由本入口接管：
 * 1) window.tabRenderers['tab-inference']（router 进视图/头部刷新）→ refreshSeq
 *    自增（面板快照重读 + 池索引重取）；
 * 2) store.on('tab_active')：isGroupActive('tab-inference') 进/离 → active 翻转
 *    + activeSeq 自增（进入重取；离页不重取）。fallback 判据 tabId ===
 *    'tab-models'：store A2 起 tab_active 载荷 = 六区壳 id（tab-<view>），
 *    非内容组 id（isGroupActive 主路径不可用时的兜底判据须同壳口径）。
 * store 无 off——岛与页面同生命周期，不退订。孤儿动作桥（goto-deploy/
 * goto-cloud-connect/cpm-toggle）与 Tab 持久化在面板内自管。 */

function isModelsHash(): boolean {
  return window.location.hash.startsWith("#/models");
}

function ModelsIsland() {
  const [tab, setTab] = useState(() => ({ active: isModelsHash(), seq: 0, refresh: 0 }));
  useEffect(() => {
    const onRenderer = () => {
      setTab((s) => ({ active: true, seq: s.seq, refresh: s.refresh + 1 }));
    };
    window.tabRenderers = window.tabRenderers ?? {};
    const prev = window.tabRenderers["tab-inference"];
    window.tabRenderers["tab-inference"] = onRenderer;
    const onTabActive = (tabId: string) => {
      const on = typeof window.store?.isGroupActive === "function"
        ? window.store.isGroupActive("tab-inference")
        : tabId === "tab-models";
      setTab((s) => ({ active: on, seq: s.seq + 1, refresh: s.refresh }));
    };
    window.store?.on?.("tab_active", onTabActive);
    return () => {
      if (window.tabRenderers?.["tab-inference"] === onRenderer) {
        if (prev === undefined) delete window.tabRenderers["tab-inference"];
        else window.tabRenderers["tab-inference"] = prev;
      }
    };
  }, []);
  return <ModelsPanel active={tab.active} activeSeq={tab.seq} refreshSeq={tab.refresh} />;
}

const mount = document.getElementById("af-island-models-main");
if (mount) {
  createRoot(mount).render(<ModelsIsland />);
}
