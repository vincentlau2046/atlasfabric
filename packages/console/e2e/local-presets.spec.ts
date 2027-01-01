// AtlasInfer 分模型全长上下文典配与场景化一键切换 8 矩阵（4 视口 × 明暗双主题）真网关 E2E（0.1.79）。
import { expect, test } from "@playwright/test";

test.beforeEach(async ({ page }, info) => {
  await page.addInitScript(
    (theme) => localStorage.setItem("theme", theme),
    info.project.use.colorScheme ?? "dark",
  );
});

test.describe("AtlasInfer 场景化典配目录与三层规划（8 矩阵）", () => {
  test("按模型切换独立长上下文场景 + 顶部场景快捷控制栏 + 实时规划与 tuning.conf 预览 + 无横向溢出", async ({ page }) => {
    await page.goto("#/local");
    await expect(page.getByTestId("scene-switcher-bar")).toBeVisible();
    await expect(page.getByTestId("scene-host-strip")).toBeVisible();
    await expect(page.getByTestId("scene-active-badge")).toBeVisible();

    const catalog = page.getByTestId("local-preset-catalog");
    await expect(catalog).toBeVisible();
    await expect(page.getByTestId("local-preset-count")).toContainText("8 档内置典配");

    const modelSel = page.getByTestId("preset-catalog-model-select");
    const presetSel = page.getByTestId("preset-catalog-preset-select");

    // Muse 独立 4 档（含 256K / 512K / 1M，零短序列）
    await modelSel.selectOption("muse-glimmer-1.5-30b-nvfp4");
    const museOpts = await presetSel.locator("option").evaluateAll((els) =>
      els.map((e) => (e as HTMLOptionElement).value),
    );
    expect(museOpts).toHaveLength(4);
    expect(museOpts).toContain("muse-glimmer-1.5-30b-nvfp4/workstation-512k-c6");
    expect(museOpts).toContain("muse-glimmer-1.5-30b-nvfp4/monorepo-1m-c2");

    // 切换至 Qwen4 独立 4 档
    await modelSel.selectOption("qwen4-35b-a3b-nvfp4");
    const qwenOpts = await presetSel.locator("option").evaluateAll((els) =>
      els.map((e) => (e as HTMLOptionElement).value),
    );
    expect(qwenOpts).toHaveLength(4);
    expect(qwenOpts).toContain("qwen4-35b-a3b-nvfp4/swarm-256k-c12");
    expect(qwenOpts).toContain("qwen4-35b-a3b-nvfp4/workstation-512k-c6");

    // 展开只读 tuning.conf 预览
    await expect(page.getByTestId("catalog-plan")).toBeVisible();
    await page.getByTestId("catalog-ini-toggle").click();
    await expect(page.getByTestId("catalog-ini-body")).toContainText("max-context");

    // 全视口无横向溢出
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true);
  });
});
