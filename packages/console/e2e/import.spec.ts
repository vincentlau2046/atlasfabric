// S2 e2e（AC-25a 前半段——预览链；apply 尾段随 S3 交付）：
//   空选择预览（differs=false 提交禁用）→ added 勾选+改名（新对象「将导入为
//   禁用条目（未写入）」+无凭据回显）→ **零写取证**（除 preview 自身 POST 外
//   其余非 GET 请求=0——S2-P3 修正口径）→ 换同形文件重置选择（selections 回空）。
// 种子单写者纪律沿 S1 M1（PUT 后无条件重读）；fixture 全合成（synth-*）。
import { expect, test } from "@playwright/test";

const ADVANCED_TOGGLE = "settings-advanced-toggle";

function exportFile(): string {
  return JSON.stringify({
    atlasfabric_profile_export: 1,
    schema_version: 1,
    source_version: "0.1.64",
    exported_at: "2026-12-26T00:00:00Z",
    profiles: [{ id: "synth-add", kind: "cloud", models: ["synth-model-x"] }],
  });
}

test.beforeEach(async () => {
  // 9175 陈旧网关占座由 global-setup 端口派生兜底；此处不额外清场。
});

test.describe("S2 profile 导入向导", () => {
  let nonPreviewWrites = 0;

  test("空选择→add+改名→未写入提示+零写→同形文件重置", async ({ page }) => {
    test.setTimeout(60_000);
    nonPreviewWrites = 0;
    page.on("request", (req) => {
      const m = req.method();
      if (m === "GET" || m === "HEAD" || m === "OPTIONS") return;
      if (req.url().includes("/admin/config/import/preview")) return;  // 豁免自身
      nonPreviewWrites += 1;
    });
    // 闪败取证：preview 4xx/5xx 时打印状态+响应体（issues 进 report）
    page.on("response", async (res) => {
      if (res.url().includes("/admin/config/import/preview") && res.status() >= 400) {
        console.log("PREVIEW_FAIL", res.status(),
          (await res.text().catch(() => "")).slice(0, 300));
      }
    });

    await page.goto("/#/settings");
    await page.getByTestId(ADVANCED_TOGGLE).click();
    const fileInput = page.getByTestId("profile-import-file");
    await fileInput.setInputFiles({
      name: "export.json", mimeType: "application/json", buffer: Buffer.from(exportFile()),
    });
    const groups = page.getByTestId("profile-import-groups");
    await expect(groups).toBeVisible();

    // 空选择：added 行默认「不导入」，提交禁用
    const action = page.getByTestId("profile-import-action-synth-add");
    await expect(action).toHaveValue("none");
    await expect(page.getByTestId("profile-import-submit")).toBeDisabled();

    // 改名导入：新对象提示「将导入为禁用条目（未写入）」+无凭据回显
    await action.selectOption("rename");
    const renameInput = page.getByTestId("profile-import-rename-synth-add");
    await expect(renameInput).toBeVisible();
    await renameInput.fill("synth-renamed");
    await expect(page.getByTestId("profile-import-row-synth-add"))
      .toContainText("将导入为禁用条目（未写入）");
    await expect(page.getByTestId("profile-import-row-synth-add"))
      .not.toContainText("credential_ref");
    // 确认行：对账四元组在场（SHA256 前 12 位+源版本+目标实例）
    await expect(page.getByTestId("profile-import-confirm")).toContainText("源版本：0.1.64");
    await expect(page.getByTestId("profile-import-confirm")).toContainText("目标实例：");
    // 提交仍禁用（J6 未勾认）
    await expect(page.getByTestId("profile-import-submit")).toBeDisabled();

    // 同形文件重换：选择重置回空（selections=[{"id":..,"action":"none"} 不进载荷]）
    await fileInput.setInputFiles({
      name: "export.json", mimeType: "application/json", buffer: Buffer.from(exportFile()),
    });
    await expect(page.getByTestId("profile-import-action-synth-add")).toHaveValue("none");

    // 零写取证：除 preview 自身 POST 外，全程无非 GET 请求
    expect(nonPreviewWrites).toBe(0);
  });
});
