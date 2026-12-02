import { resolve } from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 岛构建（P1b 接缝，atlasfabric-plan §5.1）：每岛独立自包含 ES bundle →
// dist/islands/<name>.js(+css)。与 console 整页构建（vite.config.ts，singlefile）
// 产物并存于 dist/，经 dist-sync 一并入库 InferFabric dashboard/dist/。
// emptyOutDir=false：整页构建先行产 index.html，岛构建不得清场。
export default defineConfig({
  plugins: [react()],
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
