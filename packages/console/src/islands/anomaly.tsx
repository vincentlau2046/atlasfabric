import { QueryClient, QueryClientProvider, useQueryClient } from "@tanstack/react-query";
import { createRoot } from "react-dom/client";
import { useEffect } from "react";
import { AnomalyPanel } from "../features/anomaly/AnomalyPanel";
import "../features/anomaly/anomaly.css";

/* P2 槽位1 — anomaly 岛入口：挂载点 #af-island-anomaly（InferFabric island
 * 接缝注入，legacy section#tab-anomaly 之下）。岛内自持 QueryClient。
 *
 * legacy 双触发器接管（评审发现1——缺任一，页面即冻结在挂载数据）：
 * 1) 头部「立即刷新」按钮 → store.forceRefresh() 按 activeGroups 调
 *    window.tabRenderers['tab-anomaly'](snap)（store.js:306 对缺席渲染器
 *    静默跳过）——岛必须注册这个槽；
 * 2) 切到本子页 → store.emit('tab_active', tab)（anomaly.js:217-221 契约，
 *    isGroupActive('tab-anomaly') 守卫，非本页激活不重取）。
 * 另保留 window.doAnomRefresh 桥（legacy 同名全局，外部调用者兼容面）。
 * legacy store 无 off（store.js 仅 on）——岛与页面同生命周期，不退订。 */

function AnomalyIsland() {
  const qc = useQueryClient();
  useEffect(() => {
    const invalidate = () => { void qc.invalidateQueries({ queryKey: ["anomalies"] }); };
    window.doAnomRefresh = invalidate;
    window.tabRenderers = window.tabRenderers ?? {};
    const prev = window.tabRenderers["tab-anomaly"];
    window.tabRenderers["tab-anomaly"] = invalidate;
    const onTabActive = (tab: string) => {
      const active = typeof window.store?.isGroupActive === "function"
        ? window.store.isGroupActive("tab-anomaly")
        : tab === "tab-anomaly";
      if (active) invalidate();
    };
    window.store?.on?.("tab_active", onTabActive);
    return () => {
      delete window.doAnomRefresh;
      if (window.tabRenderers?.["tab-anomaly"] === invalidate) {
        if (prev === undefined) delete window.tabRenderers["tab-anomaly"];
        else window.tabRenderers["tab-anomaly"] = prev;
      }
    };
  }, [qc]);
  return <AnomalyPanel />;
}

const mount = document.getElementById("af-island-anomaly");
if (mount) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
  });
  createRoot(mount).render(
    <QueryClientProvider client={queryClient}>
      <AnomalyIsland />
    </QueryClientProvider>,
  );
}
