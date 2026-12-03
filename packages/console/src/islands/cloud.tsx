import { QueryClient, QueryClientProvider, useQueryClient } from "@tanstack/react-query";
import { createRoot } from "react-dom/client";
import { useEffect, useState } from "react";
import { CloudModelsGroup } from "../features/cloud/CloudModelsGroup";
import { CloudPanel } from "../features/cloud/CloudPanel";
import "../features/cloud/cloud.css";

/* P2 槽位10 — cloud 双挂载共享 bundle 入口（legacy cloud.js 全量退场）：
 * InferFabric ISLANDS["cloud"] = {sub:"cloud", bundle:"cloud", js_suppressed:["cloud"]}
 * → #af-island-cloud（config 子页 section 内，region A 厂商策展；mount id
 * 随 fragment 名——security/anomaly/connect 同款口径）；
 * InferFabric ISLANDS["cloud-models"] = {bare:true, bundle:"cloud", js_suppressed:["cloud"]}
 * → #af-island-cloud-models（models 页 #infCloudGroup 内联清单，region B）。
 *
 * 两区共用【一个】QueryClient：region B 的行勾选 / region A 的策展动作共享
 * ['cloud-providers'] 缓存——任一侧 invalidate，两侧同刷（同 bundle 同文档）。
 *
 * legacy 双触发器接管（cloud.js renderCloud / tab_active 同款）：
 * region A：1) window.tabRenderers['tab-cloud']（router 进视图/头部刷新）→
 * presets+providers 重取；2) store.on('tab_active')：isGroupActive('tab-cloud')
 * 进/离 → active 翻转 + activeSeq 自增；fallback tabId === 'tab-cloud'
 * （connect 岛同款内容 id 兜底）。
 * region B：无 tabRenderer 槽（legacy 无）——store.on('tab_active')：
 * isGroupActive('tab-inference') 主路径 + tabId === 'tab-models' 壳 id 兜底
 * （legacy cloud.js:1590-1592 镜像；models-main 裸岛同款口径）。
 * store 无 off——岛与页面同生命周期，不退订。初始 active 从 hash 派生。 */

function CloudConfigIsland() {
  const qc = useQueryClient();
  const [tab, setTab] = useState(() => {
    // #/config 落地时 cloud 是默认子页（store.js VIEW_DEFAULT_SUB.config=cloud）
    // ——panel 可见；router boot 的 tab_active 先于岛模块注册，等不来纠正事件
    const h = window.location.hash;
    return { active: h === "#/config" || h.startsWith("#/config/cloud"), seq: 0 };
  });
  useEffect(() => {
    const refetch = () => {
      void qc.invalidateQueries({ queryKey: ["cloud-presets"] });
      void qc.invalidateQueries({ queryKey: ["cloud-providers"] });
    };
    window.tabRenderers = window.tabRenderers ?? {};
    const prev = window.tabRenderers["tab-cloud"];
    window.tabRenderers["tab-cloud"] = refetch;
    const onTabActive = (tabId: string) => {
      const on = typeof window.store?.isGroupActive === "function"
        ? window.store.isGroupActive("tab-cloud")
        : tabId === "tab-cloud";
      setTab((s) => ({ active: on, seq: s.seq + 1 }));
      if (on) refetch();
    };
    window.store?.on?.("tab_active", onTabActive);
    return () => {
      if (window.tabRenderers?.["tab-cloud"] === refetch) {
        if (prev === undefined) delete window.tabRenderers["tab-cloud"];
        else window.tabRenderers["tab-cloud"] = prev;
      }
    };
  }, [qc]);
  return <CloudPanel active={tab.active} activeSeq={tab.seq} />;
}

function CloudModelsIsland() {
  const qc = useQueryClient();
  const [tab, setTab] = useState(() => ({
    active: window.location.hash.startsWith("#/models"),
    seq: 0,
  }));
  useEffect(() => {
    const refetch = () => {
      void qc.invalidateQueries({ queryKey: ["cloud-providers"] });
      void qc.invalidateQueries({ queryKey: ["cloud-pools"] });
    };
    const onTabActive = (tabId: string) => {
      const on = typeof window.store?.isGroupActive === "function"
        ? window.store.isGroupActive("tab-inference")
        : tabId === "tab-models";
      setTab((s) => ({ active: on, seq: s.seq + 1 }));
      if (on) refetch();
    };
    window.store?.on?.("tab_active", onTabActive);
  }, [qc]);
  return <CloudModelsGroup active={tab.active} activeSeq={tab.seq} />;
}

const mainMount = document.getElementById("af-island-cloud");
const modelsMount = document.getElementById("af-island-cloud-models");
if (mainMount || modelsMount) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
  });
  const wrap = (node: React.ReactNode) => (
    <QueryClientProvider client={queryClient}>{node}</QueryClientProvider>
  );
  if (mainMount) createRoot(mainMount).render(wrap(<CloudConfigIsland />));
  if (modelsMount) createRoot(modelsMount).render(wrap(<CloudModelsIsland />));
}
