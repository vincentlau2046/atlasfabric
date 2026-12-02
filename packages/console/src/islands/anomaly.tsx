import { QueryClient, QueryClientProvider, useQueryClient } from "@tanstack/react-query";
import { createRoot } from "react-dom/client";
import { useEffect } from "react";
import { AnomalyPanel } from "../features/anomaly/AnomalyPanel";
import "../features/anomaly/anomaly.css";

/* P2 槽位1 — anomaly 岛入口：挂载点 #af-island-anomaly（InferFabric island
 * 接缝注入，legacy section#tab-anomaly 之下）。岛内自持 QueryClient。
 *
 * 兼容接缝：legacy 头部刷新按钮经 window.doAnomRefresh 刷新异常页——岛接管后
 * 该全局消失会静默失效；这里以 invalidateQueries 桥接（岛内 refetch）。 */

function AnomalyIsland() {
  const qc = useQueryClient();
  useEffect(() => {
    window.doAnomRefresh = () => {
      void qc.invalidateQueries({ queryKey: ["anomalies"] });
    };
    return () => { delete window.doAnomRefresh; };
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
