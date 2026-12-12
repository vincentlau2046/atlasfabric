import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
// S5（O5 设计 §2）：设计令牌全局贯通——tokens.css（ui-kit 单一源）+
// 基础组件样式 + 文档基面绑定（body/滚动条/选区/focus 环），先于 App 挂载。
import "@atlaswork/ui-kit/styles/tokens.css";
import "@atlaswork/ui-kit/components/components.css";
import "./theme.css";
import { initTheme } from "./theme";
import App from "./App";

// R-O5-5：渲染前复位主题（localStorage 'theme' → dataset），避免主题闪变。
initTheme();

// K1：服务端状态一律 TanStack Query——本地控制台不需要窗口聚焦重取；
// 失败轻重试 1 次（轮询语义，下一轮询自然重试兜底）。
const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
);
