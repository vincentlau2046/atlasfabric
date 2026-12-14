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
  // MP09（#127 联合验收）：四视口×双主题矩阵（CLAUDE.md e2e 门禁口径）
  projects: (["chrome-light", "chrome-dark"] as const).flatMap((theme) => {
    const colorScheme = theme.endsWith("dark") ? ("dark" as const) : ("light" as const);
    return [
      { name: `${theme}-desktop`, use: { browserChannel: undefined, channel: process.env.PLAYWRIGHT_CHANNEL ?? "chrome", colorScheme, viewport: { width: 1440, height: 900 } } },
      { name: `${theme}-laptop`, use: { channel: process.env.PLAYWRIGHT_CHANNEL ?? "chrome", colorScheme, viewport: { width: 1280, height: 800 } } },
      { name: `${theme}-tablet`, use: { channel: process.env.PLAYWRIGHT_CHANNEL ?? "chrome", colorScheme, viewport: { width: 834, height: 1112 } } },
      { name: `${theme}-mobile`, use: { channel: process.env.PLAYWRIGHT_CHANNEL ?? "chrome", colorScheme, viewport: { width: 390, height: 844 } } },
    ];
  }),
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
    // Q13 冷启动三件套（#142 裁决①）：webServer stdout/stderr 落文件，
    // 用例失败时经 trace/报告可查首启重萃取窗输出（stderr 快照位）。
    stdout: "pipe",
    stderr: "pipe",
  },
  reporter: process.env.AF_PW_REPORTER
    ? [process.env.AF_PW_REPORTER as "list"]
    : [["list"], ["html", { open: "never", outputFolder: "playwright-report" }]],
});
