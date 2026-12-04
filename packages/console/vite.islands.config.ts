import { existsSync } from "node:fs";
import { resolve } from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 岛构建（P1b/P2 接缝，atlasfabric-plan §5.1）：**逐岛独立构建**（scripts/
// build-islands.mjs 以 ISLAND 环境变量驱动循环）——每岛一个自包含 ES bundle
// + 同名 CSS（dist/islands/<name>.js + <name>.css），与 InferFabric 岛片段
// 契约（外链 /dist/islands/<name>.js + 可选 <name>.css）严格对齐。
// 不用单次多入口：vite 会产出共享 chunk（哈希名）+ 合并 CSS，破坏
// 「每岛自包含、按名寻址」的接缝契约。
const island = process.env.ISLAND;
if (!island || !existsSync(resolve(__dirname, "src/islands", `${island}.tsx`))) {
  throw new Error(`vite.islands.config: ISLAND env 未设或岛入口缺失: ${island ?? "(none)"}`);
}

export default defineConfig({
  plugins: [react()],
  // 岛 bundle 由浏览器直接消费（无下游打包器）——lib 模式不注入
  // process.env.NODE_ENV，须显式 define（否则 React 生产入口崩在 process 引用）。
  define: {
    "process.env.NODE_ENV": JSON.stringify("production"),
  },
  build: {
    outDir: "dist/islands",
    emptyOutDir: false, // 多岛循环共享 outDir；整页构建（vite.config.ts）负责清场
    lib: {
      entry: resolve(__dirname, "src/islands", `${island}.tsx`),
      formats: ["es"],
      fileName: () => `${island}.js`,
      cssFileName: island,
    },
  },
});
