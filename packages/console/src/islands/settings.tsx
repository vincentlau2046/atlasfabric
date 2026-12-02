import { QueryClient, QueryClientProvider, useQueryClient } from "@tanstack/react-query";
import { createRoot } from "react-dom/client";
import { useEffect, useState } from "react";
import { SettingsPanel } from "../features/settings/SettingsPanel";
import "../features/settings/settings.css";

/* P2 槽位5 — settings 岛入口：挂载点 #af-island-settings（InferFabric
 * island 接缝注入，legacy section#tab-settings 之下，整页四卡 + 一次性
 * key 回显区随岛换装退场，js_suppressed=["settings"] 见 InferFabric
 * ISLANDS 注册注释）。岛内自持 QueryClient。
 *
 * legacy 双触发器接管（packs 岛同款配方）：
 * 1) 头部「立即刷新」→ store.forceRefresh() 调 window.tabRenderers
 *    ['tab-settings']——legacy 该槽 = clearReveal + loadStatus +
 *    renderGatewayAbout；岛侧接管为 seq 自增（面板 [activeSeq] 效应
 *    清明文）+ status 重取；网关控制卡走面板内 sync_meta 订阅重渲染
 *    （forceRefresh → snapshot → store.set('sync_meta') 事件链）；
 * 2) store.on('tab_active')：进入本子页（#/config/sys）→ seq 自增 +
 *    status 重取；切离 → seq 自增（面板清一次性明文）+ 不重取。
 * legacy store 无 off——岛与页面同生命周期，不退订。 */

function SettingsIsland() {
  const qc = useQueryClient();
  const [tab, setTab] = useState(() => ({
    active: window.location.hash.startsWith("#/config/sys"),
    seq: 0,
  }));
  useEffect(() => {
    const refetch = () => {
      void qc.invalidateQueries({ queryKey: ["settings-status"] });
    };
    const onRenderer = () => {
      setTab((s) => ({ active: true, seq: s.seq + 1 }));   // legacy tabRenderers clearReveal 同款
      refetch();
    };
    window.tabRenderers = window.tabRenderers ?? {};
    const prev = window.tabRenderers["tab-settings"];
    window.tabRenderers["tab-settings"] = onRenderer;
    const onTabActive = (tabId: string) => {
      const on = typeof window.store?.isGroupActive === "function"
        ? window.store.isGroupActive("tab-settings")
        : tabId === "tab-settings";
      setTab((s) => ({ active: on, seq: s.seq + 1 }));
      if (on) refetch();
    };
    window.store?.on?.("tab_active", onTabActive);
    return () => {
      if (window.tabRenderers?.["tab-settings"] === onRenderer) {
        if (prev === undefined) delete window.tabRenderers["tab-settings"];
        else window.tabRenderers["tab-settings"] = prev;
      }
    };
  }, [qc]);
  return <SettingsPanel active={tab.active} activeSeq={tab.seq} />;
}

const mount = document.getElementById("af-island-settings");
if (mount) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
  });
  createRoot(mount).render(
    <QueryClientProvider client={queryClient}>
      <SettingsIsland />
    </QueryClientProvider>,
  );
}
