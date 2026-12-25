# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: pools.spec.ts >> 0.1.29 池页 Playwright（首页队列与异常态） >> 首页默认展开完整配置队列（标签/来源/顺位）——F03
- Location: e2e/pools.spec.ts:46:3

# Error details

```
Error: expect(locator).toContainText(expected) failed

Locator: getByTestId('sb-row-fabric-web').getByTestId('sb-queue-out-fabric-web').locator('li').first()
Expected substring: "dead-two"
Received string:    "01dead-model云端 · ghost-provider · 首选no_evidence↑↓置首"
Timeout: 5000ms

Call log:
  - Expect "toContainText" getByTestId('sb-row-fabric-web').getByTestId('sb-queue-out-fabric-web').locator('li').first() with timeout 5000ms
  - waiting for getByTestId('sb-row-fabric-web').getByTestId('sb-queue-out-fabric-web').locator('li').first()
    9 × locator resolved to <li>…</li>
      - unexpected value "01dead-model云端 · ghost-provider · 首选no_evidence↑↓置首"

```

```yaml
- listitem:
  - text: "01"
  - strong: dead-model
  - text: 云端 · ghost-provider · 首选 no_evidence
  - button "上移 cloud:ghost-provider/dead-model" [disabled]: ↑
  - button "下移 cloud:ghost-provider/dead-model": ↓
  - button "置首 cloud:ghost-provider/dead-model" [disabled]: 置首
```

# Test source

```ts
  1   | // 0.1.29 R1（#128 评审 F03/F04/F05）：Playwright 首页队列与异常态两场景。
  2   | // 真网关（webServer 起服）+ 管理面 API 预置池配置；断言面=用户可见呈现。
  3   | import { expect, test } from "@playwright/test";
  4   | 
  5   | const POOL_BODY = {
  6   |   pools: {
  7   |     "fabric-web": {
  8   |       enabled: true,
  9   |       strategy: "priority_failover",
  10  |       allowed_locations: ["cloud"],
  11  |       allow_cross_location: false,
  12  |       max_attempts: 3,
  13  |       deadline_ms: 60000,
  14  |       candidates: [
  15  |         { id: "c1", priority: 1, kind: "cloud", provider: "ghost-provider", model_id: "dead-model" },
  16  |         { id: "c2", priority: 2, kind: "cloud", provider: "ghost-two", model_id: "dead-two" },
  17  |       ],
  18  |     },
  19  |   },
  20  | };
  21  | 
  22  | async function seedPools(request: import("@playwright/test").APIRequestContext) {
  23  |   // Q13 并行稳态（8 project 共享一网关 root）：幂等种子——内容等价即零写。
  24  |   // 冷启动首轮 8 并发 GET→PUT 有竞窗，但 read-only 用例先行把编辑写推到
  25  |   // 最后，且编辑用例保存后复原顺序（净变零）——测试期 revision 恒定。
  26  |   const view = await (await request.get("/admin/pools")).json();
  27  |   const current = JSON.stringify((view as { pools?: unknown }).pools ?? {});
  28  |   const want = JSON.stringify(POOL_BODY.pools);
  29  |   if (current === want) return;
  30  |   const res = await request.put("/admin/pools", { data: { expected_revision: view.revision, ...POOL_BODY } });
  31  |   if (res.status() === 409) {
  32  |     const fresh = await (await request.get("/admin/pools")).json();
  33  |     await request.put("/admin/pools", { data: { expected_revision: fresh.revision, ...POOL_BODY } });
  34  |   }
  35  | }
  36  | 
  37  | test.beforeAll(async ({ request }) => {
  38  |   await seedPools(request);
  39  | });
  40  | 
  41  | test.beforeEach(async ({ page }, info) => {
  42  |   await page.addInitScript((theme) => localStorage.setItem("theme", theme), info.project.use.colorScheme ?? "dark");
  43  | });
  44  | 
  45  | test.describe("0.1.29 池页 Playwright（首页队列与异常态）", () => {
  46  |   test("首页默认展开完整配置队列（标签/来源/顺位）——F03", async ({ page }) => {
  47  |     await page.goto("/");
  48  |     await page.getByTestId("nav-pools").click();
  49  |     const row = page.getByTestId("sb-row-fabric-web");
  50  |     await expect(row).toBeVisible();
  51  |     const queue = row.getByTestId("sb-queue-out-fabric-web");
  52  |     await expect(queue.locator("li").first()).toContainText("dead-model");
  53  |     await expect(queue.locator("li").first()).toContainText("云端 · ghost-provider · 首选");
  54  |     await expect(queue.locator("li").last()).toContainText("dead-two");
  55  |     await expect(queue.locator("li").last()).toContainText("ghost-two");
  56  |     expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  57  |     // 0.1.34 Q13 T6（#140 裁决）：旧内嵌矩形互斥断言已由 F03 三独立断言接替。
  58  |     // Q13 并行终修（关键）：编辑保存是**写用例**——同一用例 × 8 project 并行
  59  |     // 时各自首存+复原互撞 CAS（16 写竞窗），此前一切 seed 修复均未触及。
  60  |     // 解：写链只在单 project（chrome-light-desktop）执行，其余 project 到此
  61  |     // 为止（只读面已全断言）。写用例单例=测试期 revision 恒定。
  62  |     if (test.info().project.name !== "chrome-light-desktop") {
  63  |       return;
  64  |     }
  65  |     await row.getByRole("button", { name: "编辑模型池" }).click();
  66  |     await page.getByTestId("poledit-cand-down-c1").click();
  67  |     await page.getByTestId("poledit-save").click();
  68  |     await expect(page.getByTestId("poledit")).toBeHidden();
  69  |     await page.reload();
> 70  |     await expect(queue.locator("li").first()).toContainText("dead-two");
      |                                               ^ Error: expect(locator).toContainText(expected) failed
  71  |     // Q13 净变零：保存后复原原顺序（下一位回到首选）——8 project 共享
  72  |     // root 上全局内容恒等，其他 project 的 beforeAll 种子全程零写。
  73  |     await row.getByRole("button", { name: "编辑模型池" }).click();
  74  |     await page.getByTestId("poledit-cand-down-c2").click();
  75  |     await page.getByTestId("poledit-save").click();
  76  |     await expect(page.getByTestId("poledit")).toBeHidden();
  77  |     await page.reload();
  78  |     await expect(queue.locator("li").first()).toContainText("dead-model");
  79  |   });
  80  | 
  81  |   test("异常态：候选上游不存在 → 不可用/排除原因如实呈现（不掩盖）——F04/F05", async ({ page }) => {
  82  |     await page.goto("/");
  83  |     await page.getByTestId("nav-pools").click();
  84  |     const row = page.getByTestId("sb-row-fabric-web");
  85  |     await expect(row).toBeVisible();
  86  |     // 双协议无就绪目标（幽灵 provider）→ 状态面呈错误而非静默主力直达
  87  |     await expect(row).toContainText(/不可用|首选未就绪|无就绪|失败/);
  88  |   });
  89  | 
  90  |   test("异常态：管理读失败 → 错误横幅如实浮出（路由中断注入）", async ({ page }) => {
  91  |     await page.route("**/admin/pools", (route) => route.abort());
  92  |     await page.goto("/");
  93  |     await page.getByTestId("nav-pools").click();
  94  |     await expect(page.getByText(/读取池配置失败/)).toBeVisible();
  95  |   });
  96  | });
  97  | 
  98  | test.describe("0.1.34 池页 F03 语义修（默认态/记忆/布局三独立）", () => {
  99  |   test.beforeEach(async ({ page }, info) => {
  100 |     await page.addInitScript((theme) => localStorage.setItem("theme", theme), info.project.use.colorScheme ?? "dark");
  101 |   });
  102 | 
  103 |   test("F03a 默认态：fresh profile 首访队列全展开且内容完整（collapsed.v1 预清）", async ({ page, request }) => {
  104 |     // W3 并发实测：多 spec 并行后置首写用例的复原窗口可被本用例读到——
  105 |     // 断言前幂等重种子（内容等价即零写，CAS 重试同 beforeAll）。
  106 |     await seedPools(request);
  107 |     await page.addInitScript(() => localStorage.removeItem("atlasfabric.pools.collapsed.v1"));
  108 |     await page.goto("/");
  109 |     await page.getByTestId("nav-pools").click();
  110 |     const row = page.getByTestId("sb-row-fabric-web");
  111 |     await expect(row).toBeVisible();
  112 |     const disc = page.getByTestId("sb-queue-fabric-web");
  113 |     await expect(disc).toHaveAttribute("aria-expanded", "true");
  114 |     const queue = page.getByTestId("sb-queue-out-fabric-web");
  115 |     await expect(queue.locator("li").first()).toContainText("dead-model");
  116 |     await expect(queue.locator("li").first()).toContainText("云端 · ghost-provider · 首选");
  117 |     await expect(queue.locator("li").last()).toContainText("dead-two");
  118 |   });
  119 | 
  120 |   test("F03b 记忆：折叠 → 刷新 → 记忆保持（warm 态红转特性回归钉）", async ({ page }) => {
  121 |     await page.goto("/");
  122 |     await page.getByTestId("nav-pools").click();
  123 |     const disc = page.getByTestId("sb-queue-fabric-web");
  124 |     await expect(disc).toHaveAttribute("aria-expanded", "true");
  125 |     await disc.click();
  126 |     await expect(disc).toHaveAttribute("aria-expanded", "false");
  127 |     await page.reload();
  128 |     await expect(page.getByTestId("sb-queue-fabric-web")).toHaveAttribute("aria-expanded", "false");
  129 |     await expect(page.getByTestId("sb-queue-out-fabric-web")).toBeHidden();
  130 |     // 再展开一次：用户操作即时生效（记忆覆盖写回）
  131 |     await page.getByTestId("sb-queue-fabric-web").click();
  132 |     await expect(page.getByTestId("sb-queue-out-fabric-web")).toBeVisible();
  133 |   });
  134 | 
  135 |   test("F03c 布局：独立操作控件互斥（不含标记/徽标）+ 真实重叠反例验区分力", async ({ page }) => {
  136 |     await page.goto("/");
  137 |     await page.getByTestId("nav-pools").click();
  138 |     const row = page.getByTestId("sb-row-fabric-web");
  139 |     await expect(row).toBeVisible();
  140 |     // 正例：独立操作控件（disclosure/toggle/check）矩形互斥
  141 |     const controlsOverlap = await row.evaluate((el) => {
  142 |       const nodes = Array.from(el.querySelectorAll<HTMLButtonElement>(
  143 |         ".pool-disclosure, .af-switch, [data-testid^='sb-check-']"));
  144 |       const rects = nodes.map((n) => n.getBoundingClientRect()).filter((r) => r.width > 0);
  145 |       return rects.every((a, i) => rects.slice(i + 1).every((b) =>
  146 |         a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top));
  147 |     });
  148 |     expect(controlsOverlap).toBe(true);
  149 |     expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  150 |     // 反例（区分力守卫）：注入人为重叠控件对 → 同一判定必须变红
  151 |     const injectedOverlap = await row.evaluate((el) => {
  152 |       const first = el.querySelector<HTMLButtonElement>(".pool-disclosure, .af-switch, [data-testid^='sb-check-']");
  153 |       if (!first) return false;
  154 |       const r = first.getBoundingClientRect();
  155 |       const probe = document.createElement("button");
  156 |       probe.setAttribute("data-testid", "f03c-overlap-probe");
  157 |       probe.style.cssText = `position:absolute;left:${r.left - el.getBoundingClientRect().left + 4}px;top:${r.top - el.getBoundingClientRect().top + 4}px;width:40px;height:20px;z-index:1`;
  158 |       el.style.position = "relative";
  159 |       el.appendChild(probe);
  160 |       // 零控件空转守卫（#142 复核注）：无控件=判定无意义，直接红
  161 |       const nodes = Array.from(el.querySelectorAll<HTMLButtonElement>(
  162 |         ".pool-disclosure, .af-switch, [data-testid^='sb-check-'], [data-testid='f03c-overlap-probe']"));
  163 |       if (nodes.length < 2) return true;
  164 |       const rects = nodes.map((n) => n.getBoundingClientRect()).filter((r) => r.width > 0);
  165 |       const overlapped = rects.some((a, i) => rects.slice(i + 1).some((b) =>
  166 |         !(a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top)));
  167 |       probe.remove();
  168 |       return overlapped;
  169 |     });
  170 |     expect(injectedOverlap).toBe(true);
```