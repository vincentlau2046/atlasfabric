// 0.1.29 R1（#128 评审 F03/F04/F05）：Playwright 首页队列与异常态两场景。
// 真网关（webServer 起服）+ 管理面 API 预置池配置；断言面=用户可见呈现。
import { expect, test } from "@playwright/test";

const POOL_BODY = {
  pools: {
    "fabric-web": {
      enabled: true,
      strategy: "priority_failover",
      allowed_locations: ["cloud"],
      allow_cross_location: false,
      max_attempts: 3,
      deadline_ms: 60000,
      candidates: [
        { id: "c1", priority: 1, kind: "cloud", provider: "ghost-provider", model_id: "dead-model" },
        { id: "c2", priority: 2, kind: "cloud", provider: "ghost-two", model_id: "dead-two" },
      ],
    },
  },
};

async function seedPools(request: import("@playwright/test").APIRequestContext) {
  const res = await request.put("/admin/pools", { data: { expected_revision: 0, ...POOL_BODY } });
  if (res.status() === 409) {
    // 复用已有 root：读 revision 后重试一次（幂等种子）
    const view = await (await request.get("/admin/pools")).json();
    await request.put("/admin/pools", {
      data: { expected_revision: view.revision, ...POOL_BODY },
    });
  }
}

test.beforeEach(async ({ page }, info) => {
  await page.addInitScript((theme) => localStorage.setItem("theme", theme), info.project.use.colorScheme ?? "dark");
});

test.describe("0.1.29 池页 Playwright（首页队列与异常态）", () => {
  test("首页默认展开完整配置队列（标签/来源/顺位）——F03", async ({ page, request }) => {
    await seedPools(request);
    await page.goto("/");
    await page.getByTestId("nav-pools").click();
    const row = page.getByTestId("sb-row-fabric-web");
    await expect(row).toBeVisible();
    const queue = row.getByTestId("sb-queue-out-fabric-web");
    await expect(queue.locator("li").first()).toContainText("dead-model");
    await expect(queue.locator("li").first()).toContainText("云端 · ghost-provider · 首选");
    await expect(queue.locator("li").last()).toContainText("dead-two");
    await expect(queue.locator("li").last()).toContainText("ghost-two");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    expect(await row.evaluate((el) => {
      const rects = Array.from(el.querySelectorAll("button, select, .af-badge, .af-switch"),
        (node) => node.getBoundingClientRect()).filter((r) => r.width > 0);
      return rects.every((a, i) => rects.slice(i + 1).every((b) =>
        a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top));
    })).toBe(true);
    await row.getByRole("button", { name: "编辑模型池" }).click();
    await page.getByTestId("poledit-cand-down-c1").click();
    await page.getByTestId("poledit-save").click();
    await expect(page.getByTestId("poledit")).toBeHidden();
    await page.reload();
    await expect(queue.locator("li").first()).toContainText("dead-two");
  });

  test("异常态：候选上游不存在 → 不可用/排除原因如实呈现（不掩盖）——F04/F05", async ({ page, request }) => {
    await seedPools(request);
    await page.goto("/");
    await page.getByTestId("nav-pools").click();
    const row = page.getByTestId("sb-row-fabric-web");
    await expect(row).toBeVisible();
    // 双协议无就绪目标（幽灵 provider）→ 状态面呈错误而非静默主力直达
    await expect(row).toContainText(/不可用|首选未就绪|无就绪|失败/);
  });

  test("异常态：管理读失败 → 错误横幅如实浮出（路由中断注入）", async ({ page }) => {
    await page.route("**/admin/pools", (route) => route.abort());
    await page.goto("/");
    await page.getByTestId("nav-pools").click();
    await expect(page.getByText(/读取池配置失败/)).toBeVisible();
  });
});
