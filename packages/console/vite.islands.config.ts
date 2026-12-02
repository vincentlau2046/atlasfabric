import { resolve } from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 岛构建（P1b 接缝，atlasfabric-plan §5.1）：每岛独立自包含 ES bundle →
// dist/islands/<name>.js(+css)。与 console 整页构建（vite.config.ts，singlefile）
// 产物并存于 dist/，经 dist-sync 一并入库 InferFabric dashboard/dist/。
// emptyOutDir=false：整页构建先行产 index.html，岛构建不得清场。
export default defineConfig({
  plugins: [react()],
  // 岛 bundle 由浏览器直接消费（无下游打包器）——lib 模式不注入
  // process.env.NODE_ENV，须显式 define（否则 React 生产入口崩在 process 引用）。
  define: {
    "process.env.NODE_ENV": JSON.stringify("production"),
  },
  build: {
    outDir: "dist/islands",
    emptyOutDir: false,
    lib: {
      entry: { security: resolve(__dirname, "src/islands/security.tsx") },
      formats: ["es"],
      fileName: (_format, entryName) => `${entryName}.js`,
      cssFileName: "security",
    },
  },
});
