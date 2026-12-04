import { createRoot } from "react-dom/client";
import { useEffect, useState } from "react";
import { RoutingPanel } from "../features/routing/RoutingPanel";
import "../features/routing/routing.css";

/* P2 槽位11 段3 — routing 岛入口：挂载点 #af-island-routing（IF
 * ISLANDS["routing"]，view 级岛——无 data-sub，根节 tab-content，哈希
 * #/routing，ISLANDS 注册 js_suppressed=["model-pools"]，legacy
 * model-pools.js（2227 行）整段退场；bundle 缺失回退 legacy fragment）。
 *
 * legacy 双触发器接管（usage 岛同款配方，无 status 重取——面板自取数）：
 * 1) router 进视图 / 头部刷新 → window.tabRenderers['tab-model-pools']
 *    （store.forceRefresh 按 VIEW_GROUPS['routing'] = ['tab-model-pools']
 *    逐组派发）→ 岛侧 seq 自增（面板 [activeSeq] 效应重取）；
 * 2) store.on('tab_active')：进入（isGroupActive('tab-model-pools') 主路径
 *    ——组键 = 旧内容组 id，非壳 id；router 未载入时退回壳 id 'tab-routing'
 *    兜底）→ active + seq 自增（重取）；切离 → active=false + seq 自增。
 *
 * A04（迁移清单）：legacy store.on() 实际返回退订函数（store.js:117-123，
 * d.ts 误标 void）——本岛消费返回值，卸载时退订；不新增 off() 或全局总线。
 * RoutingIsland 具名导出为退订/重挂契约的测试面（入口自挂载行为不变）。 */

export function RoutingIsland() {
  const [tab, setTab] = useState(() => ({
    active: window.location.hash.startsWith("#/routing"),
    seq: 0,
  }));
  useEffect(() => {
    const onRenderer = () => {
      setTab((s) => ({ active: true, seq: s.seq + 1 }));
    };
    window.tabRenderers = window.tabRenderers ?? {};
    const prev = window.tabRenderers["tab-model-pools"];
    window.tabRenderers["tab-model-pools"] = onRenderer;
    const onTabActive = (tabId: string) => {
      // 组键主路径 OR 壳 id 兜底（段3评审 F3）：router 缺失时 store.switchTab
      // 存壳 id，isGroupActive('tab-model-pools') 恒假且方法存在——互斥写法
      // 让兜底永不可达。载荷是壳 id，'tab-routing' 仅在本视图激活时出现，
      // OR 无误触发面。
      const groupOn = typeof window.store?.isGroupActive === "function"
        && window.store.isGroupActive("tab-model-pools") === true;
      const on = groupOn || tabId === "tab-routing";
      setTab((s) => ({ active: on, seq: s.seq + 1 }));
    };
    const off = window.store?.on?.("tab_active", onTabActive);   // A04：消费退订
    return () => {
      if (window.tabRenderers?.["tab-model-pools"] === onRenderer) {
        if (prev === undefined) delete window.tabRenderers["tab-model-pools"];
        else window.tabRenderers["tab-model-pools"] = prev;
      }
      off?.();
    };
  }, []);
  return <RoutingPanel active={tab.active} activeSeq={tab.seq} refreshSeq={0} />;
}

const mount = document.getElementById("af-island-routing");
if (mount) {
  createRoot(mount).render(<RoutingIsland />);
}
