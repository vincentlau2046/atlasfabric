import { configDefaults, defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import { viteSingleFile } from "vite-plugin-singlefile";
import productPkg from "../product/package.json";

// D9：默认端口全数换出公认默认值；strictPort 占用即报错不静默漂移。
// 单文件构建（vite-plugin-singlefile）：对齐 InferFabric 现有「单 HTML 全内联」
// 伺服模型与 </head> token 注入契约（atlasfabric-plan v1.1 §5.1 接缝）。
// 版本戳单一事实源（0.1.40 用户裁决）：面板右下角 dist 版本 = npm 产品版本
//（packages/product/package.json）——console manifest 版本曾停更 0.1.34 致
// 面板显示与 npm 版本脱钩三版；源切 product 后 manifest 版本随 bump 位镜像。
export default defineConfig({
  plugins: [react(), viteSingleFile()],
  define: {
    __APP_VERSION__: JSON.stringify(productPkg.version),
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
