import { QueryClient, QueryClientProvider, useQueryClient } from "@tanstack/react-query";
import { createRoot } from "react-dom/client";
import { useEffect, useState } from "react";
import { ConnectPanel } from "../features/connect/ConnectPanel";
import "../features/connect/connect.css";

/* P2 槽位2 — connect 岛入口：挂载点 #af-island-connect（InferFabric island
 * 接缝注入，legacy section#tab-connect 之下）。岛内自持 QueryClient。
 *
 * legacy 双触发器接管（同 anomaly 岛配方）：
 * 1) 头部「立即刷新」→ store.forceRefresh() 按 activeGroups 调
 *    window.tabRenderers['tab-connect'](snap)——岛必须注册这个槽；
 * 2) store.on('tab_active')：进入本子页 → 重取状态；切离 → active=false
 *    （面板关弹窗、清一次性 key 输入——legacy connect.js:275-281 同语义）。
 * legacy store 无 off——岛与页面同生命周期，不退订。 */

function ConnectIsland() {
  const qc = useQueryClient();
  // active + 事件序号：legacy 对每次 tab_active 都无条件走 closeModal 分支，
  // 仅用布尔 prop 会漏「同值再事件」（初始 false → 切离仍 false）——用 seq
  // 保证面板 effect 每事件必跑，再按 active 判定是否清一次性输入。
  const [tab, setTab] = useState(() => ({
    active: window.location.hash.startsWith("#/config/connect"),
    seq: 0,
  }));
  useEffect(() => {
    const refetch = () => {
      void qc.invalidateQueries({ queryKey: ["connect-status"] });
      // legacy connect.js 每次进页同时重取 /admin/security/status——key 下拉
      // 保持最新（在「鉴权」页新建密钥后切到本页即可见，无需整页刷新）。
      void qc.invalidateQueries({ queryKey: ["security-status"] });
    };
    window.tabRenderers = window.tabRenderers ?? {};
    const prev = window.tabRenderers["tab-connect"];
    window.tabRenderers["tab-connect"] = refetch;
    const onTabActive = (tabId: string) => {
      const on = typeof window.store?.isGroupActive === "function"
        ? window.store.isGroupActive("tab-connect")
        : tabId === "tab-connect";
      setTab((s) => ({ active: on, seq: s.seq + 1 }));
      if (on) refetch();
    };
    window.store?.on?.("tab_active", onTabActive);
    return () => {
      if (window.tabRenderers?.["tab-connect"] === refetch) {
        if (prev === undefined) delete window.tabRenderers["tab-connect"];
        else window.tabRenderers["tab-connect"] = prev;
      }
    };
  }, [qc]);
  return <ConnectPanel active={tab.active} activeSeq={tab.seq} />;
}

const mount = document.getElementById("af-island-connect");
if (mount) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
  });
  createRoot(mount).render(
    <QueryClientProvider client={queryClient}>
      <ConnectIsland />
    </QueryClientProvider>,
  );
}
