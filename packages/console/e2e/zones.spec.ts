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

// W1 · AC-21（0.1.60）：参数化深链矩阵——带参直达/刷新保参/后退保参
//（FR-21 浏览器前进后退刷新可恢复可分享筛选；8 project 全矩阵）。
test.describe("W1 参数化深链", () => {
  test("带参深链直达：#/usage?window=day 渲染且 day 段激活", async ({ page }) => {
    await page.goto("#/usage?window=day");
    await expect(page.getByTestId("workbench-usage")).toBeVisible();
    await expect(page.getByTestId("usage-win-day")).toHaveClass(/is-active/);
    expect(await page.evaluate(() =>
      document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  });

  test("刷新保参：reload 后 window=day 仍在且生效", async ({ page }) => {
    await page.goto("#/usage?window=day");
    await expect(page.getByTestId("usage-win-day")).toBeVisible();
    await page.reload();
    await expect(page.getByTestId("usage-win-day")).toHaveClass(/is-active/);
  });

  test("前进后退保参：usage(带参)→pools→后退回 usage 且参数在", async ({ page }) => {
    await page.goto("#/usage?window=day");
    await expect(page.getByTestId("workbench-usage")).toBeVisible();
    await page.getByTestId("nav-pools").click();
    await expect(page.getByTestId("workbench-pools")).toBeVisible();
    await page.goBack();
    await expect(page.getByTestId("workbench-usage")).toBeVisible();
    await expect(page).toHaveURL(/window=day/);
  });

  test("成本维深链：#/usage?cost_window=7d 独立生效（两族分名）", async ({ page }) => {
    await page.goto("#/usage?cost_window=7d");
    await expect(page.getByTestId("usage-cost-win-7d")).toBeVisible();
    await expect(page.getByTestId("usage-cost-win-7d")).toHaveClass(/is-active/);
    await expect(page.getByTestId("usage-win-24h")).toHaveClass(/is-active/);
  });
});

// W2 收口补件②（AC-22 全路径）：真实跨工作台主链——StatusWorkbench 异常卡
// 点击 → URL 带白名单筛选键 → 列表只显示筛后行 → 清除筛选恢复全量且
// replaceState 不增长 history → 未知 outcome 值白名单清理不白屏。
// 网关数据面按需注桩（anomalies/requests 两端点），其余走真服。
test.describe("W2 收口 AC-22 全路径", () => {
  test("异常卡下钻→outcome 筛选→清除恢复→未知值不白屏", async ({ page }) => {
    await page.route("**/api/anomalies**", (route) => route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify({ events: [{ id: "e1", ts: new Date().toISOString(),
        category: "model", severity: "error", model: "synth-model-a",
        message: "synth engine failure" }], count: 1 }) }));
    const mkRow = (id: number, model: string, status: number, error: string | null) => ({
      id, ts: new Date().toISOString(), route: "synth/route", model, upstream: "synth-up",
      provider: "synth", key_name: null, status, duration_ms: 12, request_bytes: 10,
      response_bytes: 20, error, direction: "chat",
    });
    await page.route("**/api/requests**", (route) => route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify({ requests: [
        mkRow(101, "synth-model-a", 500, "synth upstream 500"),
        mkRow(102, "synth-model-b", 200, null),
      ] }) }));

    // ① 异常卡点击 → ② URL 带筛选键
    await page.goto("#/status");
    const go = page.getByTestId("status-anomaly-go-usage-e1");
    await expect(go).toBeVisible();
    await go.click();
    await expect(page).toHaveURL(/#\/usage\?outcome=failed$/);
    await expect(page.getByTestId("workbench-usage")).toBeVisible();

    // ③ 列表只显示筛后行（失败行在、成功行不在）
    await expect(page.getByText("synth-model-a")).toBeVisible();
    await expect(page.getByText("synth-model-b")).toHaveCount(0);

    // ④⑤ 清除筛选：URL 移除键（replaceState）+ 恢复全量 + history.length 不增长
    const lenBefore = await page.evaluate(() => history.length);
    await page.getByTestId("usage-outcome-clear").click();
    await expect(page).toHaveURL(/#\/usage$/);
    await expect(page.getByText("synth-model-a")).toBeVisible();
    await expect(page.getByText("synth-model-b")).toBeVisible();
    expect(await page.evaluate(() => history.length)).toBe(lenBefore);

    // ⑥ 未知 outcome 值：白名单清理回默认，页面正常渲染不白屏
    await page.goto("#/usage?outcome=bogus");
    await page.getByRole("button", { name: "请求排查" }).click();
    await expect(page.getByTestId("usage-outcome-seg")).toBeVisible();
    await expect(page).not.toHaveURL(/outcome=bogus/);
    await expect(page.getByTestId("workbench-usage")).toBeVisible();
  });
});

test("总览从备选冷却定位具体池，主力直达与候选异常可同时成立", async ({ page }) => {
  const modelPool = {
    enabled: true, strategy: "priority_failover", allowed_locations: ["cloud"], max_attempts: 2,
    allow_cross_location: false, deadline_ms: 60000,
    candidates: [
      { id: "first", priority: 1, kind: "cloud", provider: "synth-a", model_id: "synth-primary" },
      { id: "second", priority: 2, kind: "cloud", provider: "synth-b", model_id: "synth-backup" },
    ],
  };
  await page.addInitScript(() => localStorage.setItem("atlasfabric.pools.collapsed.v1", '["fabric-focus"]'));
  await page.route("**/admin/pools", (route) => route.fulfill({
    json: { pools: { "fabric-focus": modelPool, "fabric-other": modelPool }, revision: 1 },
  }));
  await page.route("**/admin/pools/status", (route) => route.fulfill({
    json: { pools: { "fabric-focus": {
      openai: { chosen: { id: "first" }, error: null, decisions: [], compatible_count: 1 },
      health: {
        observed_at: Math.floor(Date.now() / 1000),
        summary: { openai: { available: 1, total: 2, exclusions: { cooldown: 1 } } },
        candidates: {
          second: { state: "cooling", scope: "target", remaining_ms: 60000, probe_in_flight: false },
        },
      },
    } } },
  }));
  await page.goto("#/status");
  await expect(page).toHaveTitle("AtlasFabric");
  await expect(page.getByTestId("atlasfabric-logo")).toBeVisible();
  await expect(page.getByText("@AtlasWork")).toBeVisible();
  await page.getByTestId("status-health-go-fabric-focus").click();
  await expect(page).toHaveURL(/#\/pools\?pool=fabric-focus$/);
  const row = page.getByTestId("sb-row-fabric-focus");
  await expect(row).toHaveAttribute("data-focused", "true");
  await expect(row).toContainText("预计命中第 1 位");
  await expect(page.getByTestId("sb-queue-out-fabric-focus")).toBeVisible();
  await page.getByTestId("sb-health-filter").selectOption("candidate_issue");
  await expect(row).toBeVisible();
  await expect(page.getByTestId("sb-row-fabric-other")).toHaveCount(0);
  await page.getByTestId("sb-health-filter").selectOption("all");
  await page.getByRole("navigation", { name: "可见路由池" }).getByRole("button", { name: /fabric-other/ }).click();
  const otherRow = page.getByTestId("sb-row-fabric-other");
  await expect(otherRow).toHaveAttribute("data-focused", "true");
  await expect(row).toHaveCount(0);
  await otherRow.getByRole("button", { name: "编辑模型池" }).click();
  await page.getByTestId("poledit-enabled").uncheck();
  await page.goBack();
  await page.getByTestId("shell-leave-stay").click();
  await expect(page).toHaveURL(/#\/pools\?pool=fabric-other$/);
  await expect(page.getByTestId("poledit-enabled")).not.toBeChecked();

  await page.getByTestId("poledit-cancel").click();
  await page.goto("#/usage?cost_window=7d");
  await expect(page.getByTestId("usage-cost-win-7d")).toBeVisible();
  await page.getByTestId("nav-pools").click();
  await row.getByRole("button", { name: "编辑模型池" }).click();
  await page.getByTestId("poledit-enabled").uncheck();
  await page.goBack();
  await expect(page.getByTestId("shell-leave-guard")).toBeVisible();
  await expect(page).toHaveURL(/#\/usage\?cost_window=7d$/);
  await page.getByTestId("shell-leave-go").click();
  await expect(page.getByTestId("usage-cost-win-7d")).toBeVisible();
  await expect(page.getByTestId("usage-cost-win-7d")).toHaveAttribute("aria-pressed", "true");
});
