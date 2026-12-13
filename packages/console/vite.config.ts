/// <reference types="vitest/config" />
import { configDefaults, defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import { viteSingleFile } from "vite-plugin-singlefile";
import pkg from "./package.json";

// D9：默认端口全数换出公认默认值；strictPort 占用即报错不静默漂移。
// 单文件构建（vite-plugin-singlefile）：对齐 InferFabric 现有「单 HTML 全内联」
// 伺服模型与 </head> token 注入契约（atlasfabric-plan v1.1 §5.1 接缝）。
export default defineConfig({
  plugins: [react(), viteSingleFile()],
  define: {
    __APP_VERSION__: JSON.stringify(pkg.version),
  },
  server: {
    port: 9173,
    strictPort: true,
  },
  preview: {
    port: 9174,
    strictPort: true,
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: "./src/test-setup.ts",
    exclude: [...configDefaults.exclude, "e2e/**"],  // 0.1.29：Playwright 面归 playwright test（config e2e/testDir），vitest 不收
  },
});
