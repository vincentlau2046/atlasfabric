// W3（FR-23/AC-23）全路径 e2e：脏表单三径守卫（nav/后退/刷新）+ 冲突处置
// 链（注桩 409 模拟第二窗口写——不落真实网关配置）。真服跑 UI，数据面按需注桩。
import { expect, test } from "@playwright/test";

test.beforeEach(async ({ page }, info) => {
  await page.addInitScript((theme) => localStorage.setItem("theme", theme),
    info.project.use.colorScheme ?? "dark");
});

// 幂等预置本地引擎（真服管理面 CAS——同 pools.spec 模式；synth-* 脱敏）。
const SEED_ENGINE = { type: "generic", models: ["synth-m"], port: 9451,
  gpu_role: "none", launch: { argv: ["synth-engine", "--port", "{port}"] },
  params: { ctx_size: 512, batch_size: 32 }, anthropic_native: true };
test.beforeAll(async ({ request }) => {
  const view = await (await request.get("/admin/engines")).json() as {
    revision: number; engines: Record<string, unknown> };
  if (view.engines["e2e-l1"] != null) return;
  const res = await request.put("/admin/engines", {
    data: { engines: { ...view.engines, "e2e-l1": SEED_ENGINE }, expected_revision: view.revision } });
  if (!res.ok()) {
    const fresh = await (await request.get("/admin/engines")).json() as {
      engines: Record<string, unknown> };
    if (fresh.engines["e2e-l1"] == null) throw new Error("engine seed failed");
  }
});

test.describe("W3 脏表单离开守卫（三径）", () => {
  test("nav 拦截：留在此页零地址操作/离开切换，草稿保活", async ({ page }) => {
    await page.goto("#/local");
    const port = page.getByTestId("param-port");
    await expect(port).toBeVisible();
    await port.fill("9402");                                  // 编辑 → 脏
    await page.getByTestId("nav-usage").click();
    const guard = page.getByTestId("shell-leave-guard");
    await expect(guard).toBeVisible();
    await expect(page.getByTestId("workbench-local")).toBeVisible();  // 渲染未切
    expect(await page.evaluate(() => location.hash)).toBe("#/local"); // 地址未写
    await page.getByTestId("shell-leave-stay").click();
    await expect(guard).toBeHidden();
    expect(await page.evaluate(() => location.hash)).toBe("#/local");
    await expect(page.getByTestId("param-port")).toHaveValue("9402"); // 草稿保活
    await page.getByTestId("nav-usage").click();
    await page.getByTestId("shell-leave-go").click();
    await expect(page.getByTestId("workbench-usage")).toBeVisible();
    expect(await page.evaluate(() => location.hash)).toBe("#/usage");
  });

  test("后退撤销：Back 触发守卫→forward 还原地址→草稿保活无垃圾页", async ({ page }) => {
    await page.goto("#/status");
    await expect(page.getByTestId("workbench-status")).toBeVisible();
    await page.getByTestId("nav-local").click();
    const port = page.getByTestId("param-port");
    await expect(port).toBeVisible();
    await port.fill("9403");                                  // 脏
    await page.goBack();                                      // Back：地址先行
    await expect(page.getByTestId("shell-leave-guard")).toBeVisible();
    // 守卫撤销地址（seq 判向→forward()）——hash 回原项、草稿仍在
    await expect(page.getByTestId("workbench-local")).toBeVisible();
    expect(await page.evaluate(() => location.hash)).toBe("#/local");
    await expect(page.getByTestId("param-port")).toHaveValue("9403");
    // 守卫常驻（用户裁决）：离开 → 切渲染（无垃圾页——地址本就在目标项）
    await page.getByTestId("shell-leave-go").click();
    await expect(page.getByTestId("workbench-status")).toBeVisible();
    expect(await page.evaluate(() => location.hash)).toBe("#/status");
  });

  test("页面刷新（beforeunload）：dismiss=留在原页草稿不丢；accept=放行", async ({ page }) => {
    await page.goto("#/local");
    const port = page.getByTestId("param-port");
    await expect(port).toBeVisible();
    await port.fill("9404");                                  // 脏
    const dialogs: string[] = [];
    page.on("dialog", async (d) => {
      dialogs.push(d.type());
      await d.dismiss();                                      // 取消离开
    });
    // dismiss 的 reload 永不 resolve（Playwright 已知行为）——不 await，直接断言原页存续
    void page.reload().catch(() => {});
    await page.waitForTimeout(600);
    await expect(page.getByTestId("workbench-local")).toBeVisible();
    expect(dialogs.length).toBeGreaterThanOrEqual(1);          // beforeunload 触发
    expect(await page.evaluate(() => location.hash)).toBe("#/local");
    await expect(page.getByTestId("param-port")).toHaveValue("9404"); // 未刷新=草稿在
    // accept 路径：放行刷新（新 dialog 监听）
    page.removeAllListeners("dialog");
    page.on("dialog", async (d) => { dialogs.push(d.type()); await d.accept(); });
    await page.reload();
    await expect(page.getByTestId("workbench-local")).toBeVisible();
    expect(await page.evaluate(() => location.hash)).toBe("#/local"); // 刷新保 hash
  });
});

test.describe("W3 冲突处置链（注桩 409=第二窗口写）", () => {
  test("Local：保存→409→冲突面板→重锚→手动重存成功（不自动重发）", async ({ page }) => {
    let putCount = 0;
    await page.route("**/admin/engines", (route) => {
      const req = route.request();
      if (req.method() === "PUT") {
        putCount += 1;
        if (putCount === 1) {
          return route.fulfill({ status: 409,
            contentType: "application/json",
            body: JSON.stringify({ current_revision: 7 }) });
        }
        return route.fulfill({ status: 200, contentType: "application/json",
          body: JSON.stringify({ revision: 8,
            engines: (JSON.parse(req.postData() ?? "{}") as { engines: unknown }).engines }) });
      }
      return route.fallback();
    });
    await page.goto("#/local");
    const port = page.getByTestId("param-port");
    await expect(port).toBeVisible();
    await port.fill("9405");
    await page.getByTestId("param-save").click();
    const panel = page.getByTestId("local-conflict-panel");
    await expect(panel).toBeVisible();
    await expect(page.getByTestId("local-conflict-diff-body")).toBeHidden();   // 差异按需展开
    await page.getByTestId("local-conflict-diff").click();
    await expect(page.getByTestId("local-conflict-diff-body")).toBeVisible();  // 展差异
    await page.getByTestId("local-conflict-reanchor").click();
    await expect(panel).toBeHidden();
    await expect(page.getByTestId("param-save-note")).toContainText("已重锚");
    expect(putCount).toBe(1);                                             // 处置不自动重发
    await page.getByTestId("param-save").click();                         // 用户手动重存
    await expect(page.getByTestId("param-save-note")).toContainText("已保存");
    expect(putCount).toBe(2);
  });
});
