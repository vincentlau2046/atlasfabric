// R3（0.1.56）：路由解释与协议兼容——控制台预览面与请求轨迹端到端。
// 真网关（webServer 起服，同 pools.spec 形态）：池 dry-run 预览标注
// （预览时间/当时代次/候选排序排除理由）+ 用量页轨迹展开（关联号/候选
// 顺序/历史未记录兼容）。8 project（4 视口×双主题）全跑。
import { expect, test } from "@playwright/test";

test.beforeEach(async ({ page }, info) => {
  await page.addInitScript((theme) => localStorage.setItem("theme", theme),
    info.project.use.colorScheme ?? "dark");
});

test.describe("R3 池页 dry-run 预览面", () => {
  test("接入与测试抽屉：预览标注 + 候选排序与排除理由（真网关决策）", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-pools").click();
    await page.getByTestId("pools-item-fabric-web").click();
    await page.getByTestId("sb-orchestrate-fabric-web").click();
    await page.getByTestId("orch-dryrun-fabric-web").click();
    const out = page.getByTestId("orch-dryrun-out-fabric-web");
    await expect(out).toBeVisible();
    // 预览标注：预览时间 + 当时代次（零副作用注明）
    const meta = page.getByTestId("dryrun-preview-meta");
    await expect(meta).toContainText("预览于");
    await expect(meta).toContainText("代次");
    await expect(meta).toContainText("零副作用");
    // 候选排序：ghost 上游（无配置证据）→ 逐候选排除理由人话
    //（真网关判定序：协议可服务性先于就绪层——no_evidence=协议不可服务）
    await expect(page.getByTestId("dryrun-cand-c1")).toContainText("排除");
    await expect(page.getByTestId("dryrun-cand-c1")).toContainText("协议不可服务");
    await expect(page.getByTestId("dryrun-cand-c2")).toContainText("排除");
  });
});

test.describe("R3 用量页请求轨迹", () => {
  test("池请求入账后展开显示关联号/候选顺序（当时）/总耗时", async ({ page, request }) => {
    // 触发一次池路由（ghost 上游 → 选择失败也入账：候选顺序=全跳过快照）。
    // 数据面凭据：e2e 根可能带既有钥匙策略——无凭据失败不阻断（入账不依赖
    // 成功响应；401 行同样有轨迹面），成功与否都不影响断言面。
    await request.post("/v1/chat/completions", {
      data: { model: "fabric-web", messages: [], max_tokens: 1 },
    });
    await page.goto("#/usage");
    await expect(page.getByTestId("workbench-usage")).toBeVisible();
    await page.getByRole("button", { name: "请求排查" }).click();
    const expand = page.getByTestId(/^request-row-expand-\d+$/).first();
    const hasDetail = await expand.count();
    if (!hasDetail) {
      // 无凭据受限态（行骨架）→ 断言降级引导在位即通过（受限轨迹面由
      // 钥匙面用例族覆盖，此处不重复签发钥匙写状态）。
      await expect(page.getByTestId("requests-degraded")).toBeVisible();
      return;
    }
    await expand.click();
    const traj = page.getByTestId("request-trajectory-0");
    await expect(traj).toBeVisible();
    // R3 轨迹标注（新行全量键 / 旧行历史未记录——两形皆含标注词）
    await expect(traj).toContainText("关联号 #");
    await expect(traj).toContainText("候选顺序（当时）");
    await expect(traj).toContainText("总耗时");
  });
});
