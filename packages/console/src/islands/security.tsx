import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createRoot } from "react-dom/client";
import { SecurityPanel } from "../features/security/SecurityPanel";
import "../features/security/security.css";

// P1b island 入口：挂载点由 InferFabric island 接缝注入（#af-island-security，
// legacy 壳内 section#tab-security 之下——router.js 哈希契约不变，K4）。
// 岛内自持 QueryClient：与 console 整页构建互不共享（两个独立构建产物）。
const mount = document.getElementById("af-island-security");
if (mount) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
  });
  createRoot(mount).render(
    <QueryClientProvider client={queryClient}>
      <SecurityPanel />
    </QueryClientProvider>,
  );
}
