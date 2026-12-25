// S2 e2e（AC-25a 全链——R2 幂等尾段含内；R4② 三条补链）：
//   空选择预览（differs=false 提交禁用）→ added 勾选+改名（新对象「将导入为
//   禁用条目（未写入）」+无凭据回显）→ **零写取证**（除 preview 自身 POST 外
//   其余非 GET 请求=0——S2-P3 修正口径）→ 换同形文件重置选择。
//   AC-25a 尾段（R2）：本机预置改名后对象夹具→同映射再预览=无差异（禁提交）。
//   R4②：离开守卫取消零写链/413 文案链（route 注桩）/identical 重复导入禁用链。
// 种子单写者纪律沿 S1 M1（PUT 后无条件重读）；fixture 全合成（synth-*）。
import { expect, test } from "@playwright/test";

const ADVANCED_TOGGLE = "settings-advanced-toggle";

function exportFile(profiles = [{ id: "synth-add", kind: "cloud", models: ["synth-model-x"] }]): string {
  return JSON.stringify({
    atlasfabric_profile_export: 1,
    schema_version: 1,
    source_version: "0.1.64",
    exported_at: "2026-12-26T00:00:00Z",
    profiles,
  });
}

async function seedLocals(request: import("@playwright/test").APIRequestContext,
  profiles: Record<string, unknown>, mustHave: string): Promise<void> {
  // CAS 自愈重试（并行 worker 种子互撞 409——pools F03 同款纪律）；
  // 合并式写入（整图替换会被并行 spec 种子互覆——2026-12-26 实发）：
  // 每轮从当前图出发并入本测试条目，收敛后彼此共存。
  for (let i = 0; i < 8; i++) {
    const prof = await (await request.get("/admin/profiles")).json();
    const bind = await (await request.get("/admin/bindings")).json();
    const keys = await (await request.get("/admin/keys")).json();
    const merged = { ...(prof.profiles ?? {}), ...profiles };
    const res = await request.put("/admin/config", { data: {
      expected: { profiles: prof.revision, bindings: bind.revision, keys: keys.revision },
      profiles: merged,
    } });
    if (res.ok()) break;
    if (res.status() !== 409) throw new Error(`seed failed status=${res.status()}`);
    await new Promise((r) => setTimeout(r, 400));
  }
  const v2 = await (await request.get("/admin/profiles")).json();  // M1 无条件重读
  if (!v2.profiles[mustHave]) throw new Error(`profile seed failed (${mustHave})`);
}

function wireCounters(page: import("@playwright/test").Page): { writes: () => number } {
  let nonPreviewWrites = 0;
  page.on("request", (req) => {
    const m = req.method();
    if (m === "GET" || m === "HEAD" || m === "OPTIONS") return;
    if (req.url().includes("/admin/config/import/preview")) return;  // 豁免自身
    nonPreviewWrites += 1;
  });
  page.on("response", async (res) => {
    if (res.url().includes("/admin/config/import/preview") && res.status() >= 400) {
      console.log("PREVIEW_FAIL", res.status(),
        (await res.text().catch(() => "")).slice(0, 300));
    }
  });
  return { writes: () => nonPreviewWrites };
}

test.describe("S2 profile 导入向导", () => {
  test("空选择→add+改名→未写入提示+零写→同形文件重置", async ({ page }) => {
    test.setTimeout(60_000);
    const counters = wireCounters(page);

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
    expect(counters.writes()).toBe(0);
  });

  test("AC-25a 尾段（R2）：本机预置改名后对象夹具→同映射再预览=无差异", async ({ page, request }) => {
    test.setTimeout(60_000);
    const counters = wireCounters(page);
    await seedLocals(request, {
      "dst": { kind: "cloud", models: ["synth-model-x"], credential_ref: null,
        ingress: { openai: true, anthropic: true }, enabled: true,
        source: "user", note: "" },
    }, "dst");

    await page.goto("/#/settings");
    await page.getByTestId(ADVANCED_TOGGLE).click();
    await page.getByTestId("profile-import-file").setInputFiles({
      name: "export.json", mimeType: "application/json",
      buffer: Buffer.from(exportFile()),
    });
    await expect(page.getByTestId("profile-import-groups")).toBeVisible();
    await page.getByTestId("profile-import-action-synth-add").selectOption("rename");
    await page.getByTestId("profile-import-rename-synth-add").fill("dst");
    // 幂等：rename_to 已存在同内容 → skipped_identical → differs=false 禁提交
    await expect(page.getByTestId("profile-import-submit")).toBeDisabled();
    await expect(page.getByTestId("profile-import-differs"))
      .toContainText("无差异（空选择）——无可提交变更");
    expect(counters.writes()).toBe(0);
  });

  test("R4②：离开守卫取消=零写+留在本页", async ({ page }) => {
    test.setTimeout(60_000);
    const counters = wireCounters(page);
    await page.goto("/#/settings");
    await page.getByTestId(ADVANCED_TOGGLE).click();
    await page.getByTestId("profile-import-file").setInputFiles({
      name: "export.json", mimeType: "application/json", buffer: Buffer.from(exportFile()),
    });
    await expect(page.getByTestId("profile-import-groups")).toBeVisible();
    // 脏态在场 → nav 触发软守卫 → 取消（留）→ 零写
    await page.getByTestId("nav-pools").click();
    await expect(page.getByTestId("shell-leave-guard")).toBeVisible();
    await page.getByTestId("shell-leave-stay").click();
    await expect(page.getByTestId("profile-import-file")).toBeVisible();
    expect(counters.writes()).toBe(0);
  });

  test("R4②：413 文案链（客户端预检过、服务端整体拒）", async ({ page }) => {
    test.setTimeout(60_000);
    await page.route("**/admin/config/import/preview", (route) => route.fulfill({
      status: 413, contentType: "application/json",
      body: JSON.stringify({ error: "file_too_large", issues: ["超限"] }),
    }));
    await page.goto("/#/settings");
    await page.getByTestId(ADVANCED_TOGGLE).click();
    await page.getByTestId("profile-import-file").setInputFiles({
      name: "export.json", mimeType: "application/json", buffer: Buffer.from(exportFile()),
    });
    await expect(page.getByTestId("profile-import-alert"))
      .toContainText("文件超过 1 MiB 上限，整体拒绝");
  });

  test("R4②：identical 组重复导入无差异禁用链", async ({ page, request }) => {
    test.setTimeout(60_000);
    const counters = wireCounters(page);
    await seedLocals(request, {
      "local-a": { kind: "cloud", models: ["demo-model"], credential_ref: null,
        ingress: { openai: true, anthropic: true }, enabled: true,
        source: "user", note: "" },
    }, "local-a");

    await page.goto("/#/settings");
    await page.getByTestId(ADVANCED_TOGGLE).click();
    await page.getByTestId("profile-import-file").setInputFiles({
      name: "export.json", mimeType: "application/json",
      buffer: Buffer.from(exportFile([
        { id: "synth-add", kind: "cloud", models: ["synth-model-x"] },
        { id: "local-a", kind: "cloud", models: ["demo-model"] },
      ])),
    });
    await expect(page.getByTestId("profile-import-groups")).toBeVisible();
    const ident = page.getByTestId("profile-import-group-identical");
    await expect(ident).toContainText("local-a");
    await expect(ident).toContainText("无差异");
    // added 未选 → differs=false → 提交禁用（重复导入无差异语义）
    await expect(page.getByTestId("profile-import-submit")).toBeDisabled();
    expect(counters.writes()).toBe(0);
  });
});
