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
    "fabric-edit": {   // M4（实现票）：写用例专属池——fabric-web 全程所有项目只读
      // （池名必须 fabric- 起头=网关数据面约定；pool 对象 enabled:bool 必填）
      enabled: true,
      strategy: "priority_failover",
      allowed_locations: ["cloud"],
      allow_cross_location: false,
      max_attempts: 3,
      deadline_ms: 60000,
      candidates: [
        { id: "e1", priority: 1, kind: "cloud", provider: "ghost-edit", model_id: "edit-model-a" },
        { id: "e2", priority: 2, kind: "cloud", provider: "ghost-edit-two", model_id: "edit-model-b" },
      ],
    },
    "fabric-hint": {   // 0.1.69 Hint 首期 e2e：本地候选未就绪（root 无引擎注册
      // → active_services 空 → selector local_not_ready）→ dry-run 投影 hint
      enabled: true,
      strategy: "priority_failover",
      allowed_locations: ["local"],
      allow_cross_location: false,
      max_attempts: 3,
      deadline_ms: 60000,
      candidates: [
        { id: "h1", priority: 1, kind: "local", model_name: "no-such-engine-model" },
      ],
    },
  },
};

async function seedPools(request: import("@playwright/test").APIRequestContext) {
  // Q13 并行稳态（8 project 共享一网关 root）：幂等种子——内容等价即零写。
  // 冷启动首轮 8 并发 GET→PUT 有竞窗，但 read-only 用例先行把编辑写推到
  // 最后，且编辑用例保存后复原顺序（净变零）——测试期 revision 恒定。
  // S1 实测结构修复：**单写者**——种子 PUT 只归 light-desktop（写用例所在
  // worker）；其余项目只读轮询等内容就位（≤25s）。此前的多 worker 条件 PUT
  // 会撞写用例的编辑 CAS 窗（409→poledit 不关/断言读到被重置序）。
  const want = JSON.stringify(POOL_BODY.pools);
  const currentOf = async (): Promise<string> => {
    const view = await (await request.get("/admin/pools")).json();
    return JSON.stringify((view as { pools?: unknown }).pools ?? {});
  };
  if (test.info().project.name === "chrome-light-desktop") {
    if ((await currentOf()) === want) return;
    const view = await (await request.get("/admin/pools")).json();
    const res = await request.put("/admin/pools", { data: { expected_revision: view.revision, ...POOL_BODY } });
    if (res.status() === 409) {
      const fresh = await (await request.get("/admin/pools")).json();
      await request.put("/admin/pools", { data: { expected_revision: fresh.revision, ...POOL_BODY } });
    }
    return;
  }
  for (let i = 0; i < 50; i++) {          // 只读等待：50×500ms=25s
    if ((await currentOf()) === want) return;
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error("pools seed content not settled within 25s (single-writer wait)");
}

test.beforeAll(async ({ request }) => {
  await seedPools(request);
});

test.beforeEach(async ({ page }, info) => {
  await page.addInitScript((theme) => localStorage.setItem("theme", theme), info.project.use.colorScheme ?? "dark");
});

test.describe("0.1.29 池页 Playwright（首页队列与异常态）", () => {
  test("首页默认展开完整配置队列（标签/来源/顺位）——F03", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-pools").click();
    await page.getByTestId("pools-item-fabric-web").click();
    const row = page.getByTestId("sb-row-fabric-web");
    await expect(row).toBeVisible();
    await expect(page.getByTestId("pools-item-fabric-web")).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByTestId("sb-row-fabric-edit")).toHaveCount(0);
    const queue = row.getByTestId("sb-queue-out-fabric-web");
    await expect(queue.locator("li").first()).toContainText("dead-model");
    await expect(queue.locator("li").first()).toContainText("云端 · ghost-provider · 首选");
    await expect(queue.locator("li").first()).toContainText("协议不可服务");
    await expect(queue.locator("li").last()).toContainText("dead-two");
    await expect(queue.locator("li").last()).toContainText("ghost-two");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    // 0.1.34 Q13 T6（#140 裁决）：旧内嵌矩形互斥断言已由 F03 三独立断言接替。
    // Q13 并行终修（关键）：编辑保存是**写用例**——同一用例 × 8 project 并行
    // 时各自首存+复原互撞 CAS（16 写竞窗），此前一切 seed 修复均未触及。
    // 解：写链只在单 project（chrome-light-desktop）执行，其余 project 到此
    // 为止（只读面已全断言）。写用例单例=测试期 revision 恒定。
    if (test.info().project.name !== "chrome-light-desktop") {
      return;
    }
    // M4（实现票）：写链只动**专属写池 fabric-edit（池名必须 fabric- 起头——网关数据面约定）**（fabric-web 全程只读，
    // 他项目断言零竞态）。editSaveOnce 超时先 reload 查序（cand-down 非幂等——
    // 慢成功后再点会多移一位）；attempt<2 与注释一致。
    const editRow = page.getByTestId("sb-row-fabric-edit");
    const editQueue = page.getByTestId("sb-queue-out-fabric-edit");
    const orderIs = async (first: string): Promise<boolean> =>
      ((await editQueue.locator("li").first().textContent()) ?? "").includes(first);
    const editSaveOnce = async (candId: string, targetFirst: string): Promise<void> => {
      for (let attempt = 0; attempt < 2; attempt++) {   // 2 次尝试（注释与实现一致）
        await page.goto("#/pools?pool=fabric-edit");
        await expect(editRow).toBeVisible();
        await editRow.getByRole("button", { name: "编辑模型池" }).click();
        await page.getByTestId(`poledit-cand-down-${candId}`).click();
        await page.getByTestId("poledit-save").click();
        try {
          // 10s 耐心：高载慢成功≠失败（误判重试会自造 409 级联——2026-12-26 实测）
          await expect(page.getByTestId("poledit")).toBeHidden({ timeout: 10000 });
          if (await orderIs(targetFirst)) return;   // 已达目标序（含慢成功 reload 复核防多移一位）
        } catch { /* 409/未达目标序——重开重试 */ }
      }
      throw new Error(`poledit save to ${targetFirst} kept failing after 2 attempts`);
    };
    await editSaveOnce("e1", "edit-model-b");   // e1 下移 → e2 首选
    await editSaveOnce("e2", "edit-model-a");   // 复原 → e1 首选（净变零）
  });

  test("异常态：候选上游不存在 → 不可用/排除原因如实呈现（不掩盖）——F04/F05", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-pools").click();
    await page.getByTestId("pools-item-fabric-web").click();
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

test.describe("0.1.34 池页 F03 语义修（默认态/记忆/布局三独立）", () => {
  test.beforeEach(async ({ page }, info) => {
    await page.addInitScript((theme) => localStorage.setItem("theme", theme), info.project.use.colorScheme ?? "dark");
  });

  test("F03a 默认态：fresh profile 首访队列全展开且内容完整（collapsed.v1 预清）", async ({ page }) => {
    // （F03a 自种子已撤：多 worker 下会与 light-desktop 写用例的 CAS 窗口互撞
    //   ——断言自带 5s 重试覆盖写用例复原窗；若再现持续序错另开裁决）
    await page.addInitScript(() => localStorage.removeItem("atlasfabric.pools.collapsed.v1"));
    await page.goto("/");
    await page.getByTestId("nav-pools").click();
    await page.getByTestId("pools-item-fabric-web").click();
    const row = page.getByTestId("sb-row-fabric-web");
    await expect(row).toBeVisible();
    const disc = page.getByTestId("sb-queue-fabric-web");
    await expect(disc).toHaveAttribute("aria-expanded", "true");
    const queue = page.getByTestId("sb-queue-out-fabric-web");
    // M4：fabric-web 全程只读（写链移 fabric-edit）——原严格序断言零竞态复原
    await expect(queue.locator("li").first()).toContainText("dead-model");
    await expect(queue.locator("li").first()).toContainText("云端 · ghost-provider · 首选");
    await expect(queue.locator("li").last()).toContainText("dead-two");
  });

  test("F03b 记忆：折叠 → 刷新 → 记忆保持（warm 态红转特性回归钉）", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-pools").click();
    await page.getByTestId("pools-item-fabric-web").click();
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

  test("F03c 布局：目录与详情桌面并栏、窄屏堆叠，勾选独立", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-pools").click();
    await page.getByTestId("pools-item-fabric-web").click();
    const row = page.getByTestId("sb-row-fabric-web");
    await expect(row).toBeVisible();
    const item = page.getByTestId("pools-item-fabric-web");
    const check = page.getByTestId("sb-check-fabric-web");
    const itemBox = await item.boundingBox();
    const checkBox = await check.boundingBox();
    const detailBox = await row.boundingBox();
    expect(itemBox).not.toBeNull();
    expect(checkBox).not.toBeNull();
    expect(detailBox).not.toBeNull();
    expect(itemBox!.x + itemBox!.width).toBeLessThanOrEqual(checkBox!.x);
    if (page.viewportSize()!.width > 900) {
      expect(checkBox!.x + checkBox!.width).toBeLessThan(detailBox!.x);
    } else {
      expect(itemBox!.y + itemBox!.height).toBeLessThan(detailBox!.y);
      await expect(row).toBeFocused();
    }
    await check.check();
    await expect(item).toHaveAttribute("aria-pressed", "true");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  });
});

// W2 续件⑤（FR-22 刷新保形，0.1.61）：refetch 重渲染后滚动位置与展开态
// 保留（真浏览器滚动断言）。池队列默认展开（F03）且折叠态带重载记忆
//（持久偏好）——:42 的 reload 边界只约束历史项选择态（entryState 面）。
test.describe("W2 refetch 保形", () => {
  test("后台轮询重渲染：scrollY 与展开队列保留", async ({ page }) => {
    await page.goto("#/pools");
    await page.getByTestId("pools-item-fabric-web").click();
    const row = page.getByTestId("sb-row-fabric-web");
    await expect(row).toBeVisible();
    await expect(page.getByTestId("sb-queue-out-fabric-web")).toBeVisible(); // 默认展开
    // 保形不变量与页面天然高度解耦：注桩 body 最小高度保证各视口可滚动
    // （body 样式非 React 管理，refetch 重渲染不影响），消除「桌面视口 +
    // 网关无冷却态时内容不足」导致的 y=0 数据态前置（2026-12-25 实发 flake）。
    // 另关 Chrome scroll anchoring：轮询重渲染使视口上方内容高度抖动 ±4px 时
    // 浏览器会代偿滚动（400→396），属浏览器纠偏非应用丢位——关闭后代偿归零，
    // 数值等式断言保持锐利（应用级丢位=remount/clamp 仍会被抓）。
    await page.addStyleTag({ content: "html { overflow-anchor: none !important; }" });
    await page.evaluate(() => { document.body.style.minHeight = "3000px"; });
    const y = await page.evaluate(() => {
      window.scrollTo(0, 400);
      return window.scrollY;
    });
    expect(y).toBe(400);               // 注桩保证可滚达（各视口确定性）
    // 跨一次真实 status 轮询重渲染（Mac 终审 Minor：waitForResponse 取代定长
    // 等待——等到的就是触发重渲染的那次响应；+300ms 留 React 提交帧）。
    await page.waitForResponse((r) => r.url().includes("/admin/pools/status"),
      { timeout: 15000 });
    await page.waitForTimeout(300);
    expect(await page.evaluate(() => window.scrollY)).toBe(y);
    await expect(page.getByTestId("sb-queue-out-fabric-web")).toBeVisible();
  });
});

test.describe("0.1.69 Hint 首期（dry-run decisions[].hint e2e 全链）", () => {
  test("本地未就绪候选行：影响+证据按需展开+白名单动作跳 #/local（A01/A02/A03）", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-pools").click();
    await page.getByTestId("pools-item-fabric-hint").click();
    const row = page.getByTestId("sb-row-fabric-hint");
    await expect(row).toBeVisible();
    await page.getByTestId("sb-orchestrate-fabric-hint").click();
    await page.getByTestId("orch-dryrun-fabric-hint").click();
    const out = page.getByTestId("orch-dryrun-out-fabric-hint");
    await expect(out).toBeVisible();
    // 行内原理由码展示保留 + hint 影响文案（同一候选 API/UI 结论一致，A01）
    const cand = page.getByTestId("dryrun-cand-h1");
    await expect(cand).toContainText("排除");
    await expect(cand).toContainText("本地未就绪");
    const hint = page.getByTestId("dryrun-hint-h1");
    await expect(hint).toContainText("候选未进入本次预览");
    // 证据按需展开（A02）：收起态不可见，展开后含预览时点与代次
    const details = page.getByTestId("dryrun-hint-evidence-h1");
    await expect(details.locator("p")).toBeHidden();
    await details.locator("summary").click();
    await expect(details.locator("p")).toContainText(/预览于 \S+/);
    await expect(details.locator("p")).toContainText(/代次 \d+/);
    // 白名单动作（A03）：唯一可点击动作固定跳 #/local；导航后回池页由用户重发预览
    const action = page.getByTestId("dryrun-hint-action-h1");
    await expect(action).toHaveAttribute("href", "#/local");
    await expect(action).toHaveText("查看本地推理");
    await action.click();
    await expect(page).toHaveURL(/#\/local/);
  });
});
