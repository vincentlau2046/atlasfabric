// Q10 T4（0.1.45 工单 39cc）：六区矩阵——渲染+防溢出（390×844 无横向溢出）、
// 异常态（网关 500 注入→错误如实浮出）、受限态（metrics restricted_sections）、
// 剪贴板受限（复制不假报：回落成功或手动框，二形皆诚实）。
// 8 project（4 视口×亮暗）全跑；网关=webServer 真服（同 pools.spec 形态）。
import { expect, test } from "@playwright/test";

const ZONES = ["status", "pools", "local", "cloud", "usage", "settings"] as const;

test.beforeEach(async ({ page }, info) => {
  await page.addInitScript((theme) => localStorage.setItem("theme", theme),
    info.project.use.colorScheme ?? "dark");
});

test.describe("Q10 六区渲染与防溢出", () => {
  for (const zone of ZONES) {
    test(`六区渲染：#/${zone} 工作台在位 + 无横向溢出`, async ({ page }) => {
      await page.goto(`#/${zone}`);
      await expect(page.getByTestId(`workbench-${zone}`)).toBeVisible();
      // 长文本防溢出：视口内无横向滚动（390×844 最严，其余视口同断言无副作用）
      expect(await page.evaluate(() =>
        document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    });
  }

  test("导航切换闭环：六 nav 入口互切后 active 面正确", async ({ page }) => {
    await page.goto("/");
    for (const zone of ZONES) {
      await page.getByTestId(`nav-${zone}`).click();
      await expect(page.getByTestId(`workbench-${zone}`)).toBeVisible();
    }
  });
});

test.describe("Q10 异常态与受限态", () => {
  test("网关 500 注入：settings 诊断面错误如实浮出（不吞）", async ({ page }) => {
    await page.route("**/admin/diagnostics", (route) =>
      route.fulfill({ status: 500, body: JSON.stringify({ error: "boom" }) }));
    await page.goto("#/settings");
    await expect(page.getByTestId("workbench-settings")).toBeVisible();
    await expect(page.getByRole("alert").filter({ hasText: "诊断不可用" })).toBeVisible();
  });

  test("受限态：metrics restricted_sections → usage 权限不足（空数据≠需钥匙）", async ({ page }) => {
    await page.route("**/api/metrics**", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        totals: { requests: 5, ok: 5, errors: 0, tokens_in: 1, tokens_out: 1 },
        restricted_sections: ["by_pool", "by_model"],
      }),
    }));
    await page.goto("#/usage");
    await expect(page.getByTestId("workbench-usage")).toBeVisible();
    await expect(page.getByTestId("workbench-usage")).toContainText("权限不足（明细段需钥匙）");
  });

  test("剪贴板受限：复制绝不假报——回落成功或手动框（二形皆诚实）", async ({ page }) => {
    // Chromium 默认上下文无 clipboard-write 授权 → writeText reject →
    // execCommand 回退（chromium 常成功）或 manual 框；两形均为真实结果。
    await page.goto("/");
    await expect(page.getByTestId("connect-copy")).toBeVisible();
    await page.getByTestId("connect-copy").click();
    const copied = page.getByTestId("connect-copy").filter({ hasText: "已复制" });
    const manual = page.getByTestId("connect-copy-manual-text");
    await expect(copied.or(manual.first())).toBeVisible({ timeout: 5_000 });
  });
});
