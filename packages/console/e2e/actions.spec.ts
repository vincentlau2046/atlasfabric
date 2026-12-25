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
    await page.goBack();                                      // Back：地址先行到目标项
    await expect(page.getByTestId("shell-leave-guard")).toBeVisible();
    // A3 简化模型：地址暂留目标项、渲染未切（草稿保活）
    await expect(page.getByTestId("workbench-local")).toBeVisible();
    expect(await page.evaluate(() => location.hash)).toBe("#/status");
    await expect(page.getByTestId("param-port")).toHaveValue("9403");
    // 「留在此页」= history.go(delta) 回原项（不产生新项）+草稿仍在
    await page.getByTestId("shell-leave-stay").click();
    await expect(page.getByTestId("shell-leave-guard")).toBeHidden();
    expect(await page.evaluate(() => location.hash)).toBe("#/local");
    await expect(page.getByTestId("param-port")).toHaveValue("9403");
    // 再走离开向：Back → 守卫 → 离开 = 直接切渲染（地址已在目标项，零 push）
    await page.goBack();
    await expect(page.getByTestId("shell-leave-guard")).toBeVisible();
    await page.getByTestId("shell-leave-go").click();
    await expect(page.getByTestId("workbench-status")).toBeVisible();
    expect(await page.evaluate(() => location.hash)).toBe("#/status");
    // C3-A3①：离开后再 Back 不落回已弃稿的 local（零 push 保证——首项 Back
    // 可能出应用，不变量=脏工作台不复活）
    await page.goBack();
    await expect(page.getByTestId("workbench-local")).toHaveCount(0);
    expect(await page.evaluate(() => location.hash)).not.toBe("#/local");
  });

  test("C3-A3② 站内 <a> 深链预拦截：脏表单时 STAY 地址与草稿原样", async ({ page }) => {
    await page.goto("#/local");
    const port = page.getByTestId("param-port");
    await expect(port).toBeVisible();
    await port.fill("9407");
    // 注入站内锚链点击（handler 为 document 级捕获——深链面同管）
    await page.evaluate(() => {
      const a = document.createElement("a");
      a.href = "#/usage";
      document.body.appendChild(a);
      a.click();
    });
    await expect(page.getByTestId("shell-leave-guard")).toBeVisible();
    await expect(page.getByTestId("workbench-local")).toBeVisible();   // 渲染未切
    expect(await page.evaluate(() => location.hash)).toBe("#/local");  // 地址未写
    await page.getByTestId("shell-leave-stay").click();
    expect(await page.evaluate(() => location.hash)).toBe("#/local");
    await expect(page.getByTestId("param-port")).toHaveValue("9407");  // 草稿保活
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

test.describe("W3 断线三段写计数（B3/T-23）", () => {
  test("断线重试零新增→恢复核对→手动再存恰 +1", async ({ page }) => {
    // C1（增量票）：8 project 共享网关与 e2e-l1——端口按 parallelIndex 派生
    //（互不撞值），③ 成功段 stub 确定性 200（不落共享库，避免并行 CAS 互撞）。
    const portVal = String(9500 + test.info().parallelIndex * 10);
    let putCount = 0;
    let abortMode = true;
    await page.goto("#/local");
    const port = page.getByTestId("param-port");
    await expect(port).toBeVisible();
    await port.fill(portVal);
    // 断线注入在 mount 之后装（mount GET 走真服拿基线；此后 GET/PUT 全断=读回同断）
    await page.route("**/admin/engines", (route) => {
      const req = route.request();
      if (req.method() === "PUT") putCount += 1;     // 写尝试计数（断/通皆计）
      if (abortMode) return route.abort("failed");
      if (req.method() === "PUT") {
        return route.fulfill({ status: 200, contentType: "application/json",
          body: JSON.stringify({ revision: 9000 + test.info().parallelIndex,
            engines: (JSON.parse(req.postData() ?? "{}") as { engines: unknown }).engines }) });
      }
      return route.fallback();
    });
    await page.getByTestId("param-save").click();      // ① 断线写尝试 → 读回同断=无法确认
    await expect(page.getByTestId("local-verify-banner")).toContainText("无法确认");
    await expect(page.getByTestId("param-save")).toBeDisabled();   // 待核验锁存
    await page.getByTestId("param-save").click({ force: true }).catch(() => {});
    await page.getByTestId("param-save").click({ force: true }).catch(() => {});
    await page.waitForTimeout(200);
    expect(putCount).toBe(1);                          // 断线重试零新增（禁用守门）
    abortMode = false;                                 // ② 恢复联网
    await page.getByTestId("local-reverify").click();  // 重新核对（只读）
    // 并行项目写共享库会推进 revision：核对完成态=已应用|未变化 皆可
    //（不变量=不自动重发+写计数，非具体分类——C1 增量票）
    await expect(page.getByTestId("local-verify-banner")).toContainText(/已应用|未变化/);
    expect(putCount).toBe(1);                          // 核对不自动重发
    await expect(page.getByTestId("param-save")).toBeEnabled();
    await page.getByTestId("param-save").click();      // ③ 手动再保存
    await expect(page.getByTestId("param-save-note")).toContainText("已保存");
    expect(putCount).toBe(2);                          // 恰 +1
  });
});
