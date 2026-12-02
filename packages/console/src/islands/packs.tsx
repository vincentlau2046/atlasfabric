import { QueryClient, QueryClientProvider, useQueryClient } from "@tanstack/react-query";
import { createRoot } from "react-dom/client";
import { useEffect, useState } from "react";
import { PacksPanel } from "../features/packs/PacksPanel";
import { DeployPanel } from "../features/deploy/DeployPanel";
import { WizardPanel } from "../features/wizard/WizardPanel";
import "../features/packs/packs.css";
import "../features/deploy/deploy.css";

/* P2 槽位3 — packs 岛入口：挂载点 #af-island-packs（InferFabric island
 * 接缝注入，legacy section#tab-packs 之下）。岛内自持 QueryClient。
 *
 * legacy 双触发器接管（connect 岛同款配方）：
 * 1) 头部「立即刷新」→ store.forceRefresh() 按 activeGroups 调
 *    window.tabRenderers['tab-packs'](snap)——岛必须注册这个槽；
 * 2) store.on('tab_active')：进入本子页 → 重取 status+policy（目录懒加载
 *    一次，不随刷新重拉——legacy loadCatalog `_catalog ||` 守卫同款）；
 *    切离 → active=false（面板停 3s 轮询、关确认弹窗）。
 * legacy store 无 off——岛与页面同生命周期，不退订。
 *
 * 槽位4 组合：packs 岛吞并嵌套的 wizard 占位符与 deploy 表单区
 * （父 fragment 整体换装后两者 DOM 随父退场，见 InferFabric ISLANDS
 * js_suppressed 注释）——岛内由本 bundle 接管：
 * - DeployPanel：静态旧版表单（无 snapshot 依赖，恒渲染）；
 * - WizardPanel：条件渲染（open=false 即卸载 = legacy resetWizard，
 *   在途轮询 runSeq 失效即停）；packs-catalog 方式 → 关闭并滚到
 *   #pkCatalog 锚点；装载成功 → onInstalled 重取 packs-status。 */

function PacksIsland() {
  const qc = useQueryClient();
  const [tab, setTab] = useState(() => ({
    active: window.location.hash.startsWith("#/config/packs"),
    seq: 0,
  }));
  const [wizOpen, setWizOpen] = useState(false);
  useEffect(() => {
    const refetch = () => {
      void qc.invalidateQueries({ queryKey: ["packs-status"] });
      void qc.invalidateQueries({ queryKey: ["packs-policy"] });
    };
    window.tabRenderers = window.tabRenderers ?? {};
    const prev = window.tabRenderers["tab-packs"];
    window.tabRenderers["tab-packs"] = refetch;
    const onTabActive = (tabId: string) => {
      const on = typeof window.store?.isGroupActive === "function"
        ? window.store.isGroupActive("tab-packs")
        : tabId === "tab-packs";
      setTab((s) => ({ active: on, seq: s.seq + 1 }));
      if (on) refetch();
      else setWizOpen(false); // legacy tab_active resetWizard 同款——切离即关停（审查 Important-1：岛仅被 CSS 隐藏，必须显式关）
    };
    window.store?.on?.("tab_active", onTabActive);
    return () => {
      if (window.tabRenderers?.["tab-packs"] === refetch) {
        if (prev === undefined) delete window.tabRenderers["tab-packs"];
        else window.tabRenderers["tab-packs"] = prev;
      }
    };
  }, [qc]);
  return (
    <>
      <PacksPanel
        active={tab.active}
        activeSeq={tab.seq}
        onOpenWizard={() => setWizOpen(true)}
      />
      <DeployPanel />
      {wizOpen && (
        <WizardPanel
          onClose={() => setWizOpen(false)}
          onGoCatalog={() => {
            document.getElementById("pkCatalog")?.scrollIntoView({ block: "start" });
          }}
          onInstalled={() => {
            void qc.invalidateQueries({ queryKey: ["packs-status"] });
          }}
        />
      )}
    </>
  );
}

const mount = document.getElementById("af-island-packs");
if (mount) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
  });
  createRoot(mount).render(
    <QueryClientProvider client={queryClient}>
      <PacksIsland />
    </QueryClientProvider>,
  );
}
