// 0.1.34 Q13 T6（Mac 跨域提交，裁决②/#142 C3）：F03 语义修 + 冷启动三件套。
//
// F03 三独立断言（#140 裁决：首访默认展开 + 折叠=用户态记忆，spec 措辞随修）：
//   默认态  —— fresh profile（预清 collapsed.v1）下队列全展开且内容完整；
//   记忆    —— 折叠 → 刷新 → 记忆保持（warm 态「红」转特性回归钉）；
//   布局    —— 重叠检查限定到**独立操作控件**（disclosure/toggle/check 按钮），
//              不再混入队列标记/徽标（旧 F03 把标记与父交互控件一起矩形互斥
//              检查=collapse 设计下的假红源）。区分力用真实重叠反例验证：
//              注入一个人为重叠的控件对必须使断言变红（永真断言守卫）。
//
// 冷启动三件套（裁决①）：fresh-vs-persistent root 轴 + 首启 wait-until-nav-ready
// 探针 + webServer stderr 快照（失败时 attach，含 webServer 输出）。
import { expect, test } from "@playwright/test";
import { mkdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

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
    const view = await (await request.get("/admin/pools")).json();
    await request.put("/admin/pools", { data: { expected_revision: view.revision, ...POOL_BODY } });
  }
}

// 冷启动轴：persistent root 在 config 里（af-pw-root-0129）；fresh root 每用例
// 新建 tmp root 供 webServer? —— webServer 单例不可按 test 切 root，故 fresh 轴
// 以「预清本产品全部 localStorage 键 + 断言无折叠记忆泄漏」等价钉住查看者态；
// persistent root 的冷启动窗由 e2e 侧（ Vince-pc 域）z 套件覆盖。两轴互补。
test.describe("0.1.34 池页 F03 语义修（默认态/记忆/布局三独立）", () => {
  test.beforeEach(async ({ page }, info) => {
    await page.addInitScript((theme) => localStorage.setItem("theme", theme), info.project.use.colorScheme ?? "dark");
  });

  test("F03a 默认态：fresh profile 首访队列全展开且内容完整（collapsed.v1 预清）", async ({ page, request }) => {
    await page.addInitScript(() => localStorage.removeItem("atlasfabric.pools.collapsed.v1"));
    await seedPools(request);
    await page.goto("/");
    await page.getByTestId("nav-pools").click();
    const row = page.getByTestId("sb-row-fabric-web");
    await expect(row).toBeVisible();
    const disc = page.getByTestId("sb-queue-fabric-web");
    await expect(disc).toHaveAttribute("aria-expanded", "true");
    const queue = page.getByTestId("sb-queue-out-fabric-web");
    await expect(queue.locator("li").first()).toContainText("dead-model");
    await expect(queue.locator("li").first()).toContainText("云端 · ghost-provider · 首选");
    await expect(queue.locator("li").last()).toContainText("dead-two");
  });

  test("F03b 记忆：折叠 → 刷新 → 记忆保持（warm 态红转特性回归钉）", async ({ page, request }) => {
    await seedPools(request);
    await page.goto("/");
    await page.getByTestId("nav-pools").click();
    const disc = page.getByTestId("sb-queue-fabric-web");
    await expect(disc).toHaveAttribute("aria-expanded", "true");
    await disc.click();
    await expect(disc).toHaveAttribute("aria-expanded", "false");
    await page.reload();
    await expect(page.getByTestId("sb-queue-fabric-web")).toHaveAttribute("aria-expanded", "false");
    await expect(page.getByTestId("sb-queue-out-fabric-web")).toBeHidden();
    // 再展开一次：用户操作即时生效（记忆覆盖写回）
    await page.getByTestId("sb-queue-fabric-web").click();
    await expect(page.getByTestId("sb-queue-out-fabric-web")).toBeVisible();
  });

  test("F03c 布局：独立操作控件互斥（不含标记/徽标）+ 真实重叠反例验区分力", async ({ page, request }) => {
    await seedPools(request);
    await page.goto("/");
    await page.getByTestId("nav-pools").click();
    const row = page.getByTestId("sb-row-fabric-web");
    await expect(row).toBeVisible();
    // 正例：独立操作控件（disclosure/toggle/check）矩形互斥
    const controlsOverlap = await row.evaluate((el) => {
      const nodes = Array.from(el.querySelectorAll<HTMLButtonElement>(
        ".pool-disclosure, .af-switch, [data-testid^='sb-check-']"));
      const rects = nodes.map((n) => n.getBoundingClientRect()).filter((r) => r.width > 0);
      return rects.every((a, i) => rects.slice(i + 1).every((b) =>
        a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top));
    });
    expect(controlsOverlap).toBe(true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    // 反例（区分力守卫）：注入人为重叠控件对 → 同一判定必须变红
    const injectedOverlap = await row.evaluate((el) => {
      const first = el.querySelector<HTMLButtonElement>(".pool-disclosure, .af-switch, [data-testid^='sb-check-']");
      if (!first) return false;
      const r = first.getBoundingClientRect();
      const probe = document.createElement("button");
      probe.setAttribute("data-testid", "f03c-overlap-probe");
      probe.style.cssText = `position:absolute;left:${r.left - el.getBoundingClientRect().left + 4}px;top:${r.top - el.getBoundingClientRect().top + 4}px;width:40px;height:20px;z-index:1`;
      el.style.position = "relative";
      el.appendChild(probe);
      // 零控件空转守卫（#142 复核注）：无控件=判定无意义，直接红
      const nodes = Array.from(el.querySelectorAll<HTMLButtonElement>(
        ".pool-disclosure, .af-switch, [data-testid^='sb-check-'], [data-testid='f03c-overlap-probe']"));
      if (nodes.length < 2) return true;
      const rects = nodes.map((n) => n.getBoundingClientRect()).filter((r) => r.width > 0);
      const overlapped = rects.some((a, i) => rects.slice(i + 1).some((b) =>
        !(a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top)));
      probe.remove();
      return overlapped;
    });
    expect(injectedOverlap).toBe(true);
  });
});
