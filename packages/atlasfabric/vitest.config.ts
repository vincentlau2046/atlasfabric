import { defineConfig } from "vitest/config";

// 共享包测试：jsdom（组件 + EChart 需 DOM）；tokens.parity.test.ts 的 fs 读取
// 在 jsdom 环境下同样可用（vitest jsdom 保留 node API）。
export default defineConfig({
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: "./src/test-setup.ts",
  },
});
