// 0.1.29（#128 评审）：console Playwright 门禁首块——首页队列与异常态两场景。
// 拓扑：真网关伺服单文件 dist（vite-plugin-singlefile → gateway consoleIndexPath），
// 同源 /admin/*，无代理层。channel=chrome（系统浏览器，零浏览器下载——CI 装
// chromium 时可用 PLAYWRIGHT_CHANNEL 切换）。端口 9175 专用（9185 归 e2e fixtures——start 守护化驻留防互撞）。
import { defineConfig } from "@playwright/test";

const PORT = process.env.AF_PW_PORT ?? "9175"; // 专用端口（9185 归 e2e fixtures——start 守护化会驻留，避免互撞）

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    channel: process.env.PLAYWRIGHT_CHANNEL ?? "chrome",
    headless: true,
  },
  webServer: {
    command: `node ../product/bin/atlasfabric.cjs start --port ${PORT} --root "${process.env.AF_PW_ROOT ?? "/tmp/af-pw-root-0129"}"`,
    url: `http://127.0.0.1:${PORT}/api/status`,
    reuseExistingServer: true,
    timeout: 120_000,
  },
});
