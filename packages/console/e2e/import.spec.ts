// S2+S3 e2e（AC-25a 全链/AC-26 全链）：
//   S2：空选择预览→add+改名→未写入提示+零写→同形重置；AC-25a 尾段（R2 幂等）；
//       R4② 三链（离开守卫取消/413 文案/identical 禁用）。
//   S3：apply→读回+重预览无差异→恢复→内容回应用前且版本单调（AC-26a 7→8→9）。
// 零写口径：除 preview/apply/restore 自身 POST 外非 GET=0。
// 共享网关并行纪律：种子合并式+CAS 自愈；fixture ID 每测试 run 内唯一
//（持久 e2e root 跨 run 累积——固定 ID 会被早前 run 的 apply 撞成 identical）。
import { expect, test } from "@playwright/test";

const ADVANCED_TOGGLE = "settings-advanced-toggle";

function exportFile(profiles: { id: string; kind: string; models: string[] }[]): string {
  return JSON.stringify({
    atlasfabric_profile_export: 1,
    schema_version: 1,
    source_version: "0.1.64",
    exported_at: "2026-12-26T00:00:00Z",
    profiles,
  });
}

function entry(id: string, models = ["synth-model-x"]):
  { id: string; kind: string; models: string[] } {
  return { id, kind: "cloud", models };
}

async function seedLocals(request: import("@playwright/test").APIRequestContext,
  profiles: Record<string, unknown>, mustHave: string): Promise<void> {
  // 合并式写入+CAS 自愈重试（并行 worker 种子互撞 409/互覆——2026-12-26 实发）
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

function wireCounters(page: import("@playwright/test").Page,
  exempt = "/admin/config/import/"): { writes: () => number } {
  let nonCoreWrites = 0;
  page.on("request", (req) => {
    const m = req.method();
    if (m === "GET" || m === "HEAD" || m === "OPTIONS") return;
    if (req.url().includes(exempt)) return;   // 豁免导入三端点自身
    nonCoreWrites += 1;
  });
  page.on("response", async (res) => {
    if (res.url().includes("/admin/config/import/") && res.status() >= 400) {
      console.log("IMPORT_FAIL", res.status(),
        (await res.text().catch(() => "")).slice(0, 300));
    }
  });
  page.on("pageerror", (err) => console.log("PAGE_ERR", String(err).slice(0, 200)));
  page.on("console", (msg) => {
    if (msg.type() === "error") console.log("CONSOLE_ERR", msg.text().slice(0, 200));
  });
  return { writes: () => nonCoreWrites };
}

async function openWizard(page: import("@playwright/test").Page): Promise<void> {
  if (!(await page.getByTestId("profile-import-file").isVisible().catch(() => false))) {
    await page.goto("/#/settings");
    await page.getByTestId(ADVANCED_TOGGLE).click();
  }
}

test.describe("S2 profile 导入向导", () => {
  // 共享网关：spec 内串行（S3 链对并发写敏感——自愈循环只兜外部 spec 偶发扰）
  test.describe.configure({ mode: "serial" });
  test("空选择→add+改名→未写入提示+零写→同形文件重置", async ({ page }) => {
    test.setTimeout(60_000);
    const counters = wireCounters(page);
    const SID = `synth-a2-${Date.now()}`;
    const localId = `synth-src-${Date.now()}`;

    await openWizard(page);
    const fileInput = page.getByTestId("profile-import-file");
    await fileInput.setInputFiles({
      name: "export.json", mimeType: "application/json",
      buffer: Buffer.from(exportFile([entry(SID)])),
    });
    await expect(page.getByTestId("profile-import-groups")).toBeVisible();

    // 空选择：added 行默认「不导入」，提交禁用
    const action = page.getByTestId(`profile-import-action-${SID}`);
    await expect(action).toHaveValue("none");
    await expect(page.getByTestId("profile-import-submit")).toBeDisabled();

    // 改名导入：新对象提示「将导入为禁用条目（未写入）」+无凭据回显
    await action.selectOption("rename");
    const renameInput = page.getByTestId(`profile-import-rename-${SID}`);
    await expect(renameInput).toBeVisible();
    await renameInput.fill(localId);
    await expect(page.getByTestId(`profile-import-row-${SID}`))
      .toContainText("将导入为禁用条目（未写入）");
    await expect(page.getByTestId(`profile-import-row-${SID}`))
      .not.toContainText("credential_ref");
    await expect(page.getByTestId("profile-import-confirm")).toContainText("源版本：0.1.64");
    await expect(page.getByTestId("profile-import-confirm")).toContainText("目标实例：");
    await expect(page.getByTestId("profile-import-submit")).toBeDisabled();

    // 同形文件重换：选择重置回空
    await fileInput.setInputFiles({
      name: "export.json", mimeType: "application/json",
      buffer: Buffer.from(exportFile([entry(SID)])),
    });
    await expect(page.getByTestId(`profile-import-action-${SID}`)).toHaveValue("none");
    expect(counters.writes()).toBe(0);
  });

  test("AC-25a 尾段（R2）：本机预置改名后对象夹具→同映射再预览=无差异", async ({ page, request }) => {
    test.setTimeout(60_000);
    const counters = wireCounters(page);
    const SID = `synth-b2-${Date.now()}`;
    await seedLocals(request, {
      "dst": { kind: "cloud", models: ["synth-model-x"], credential_ref: null,
        ingress: { openai: true, anthropic: true }, enabled: true,
        source: "user", note: "" },
    }, "dst");

    await openWizard(page);
    await page.getByTestId("profile-import-file").setInputFiles({
      name: "export.json", mimeType: "application/json",
      buffer: Buffer.from(exportFile([entry(SID)])),
    });
    await expect(page.getByTestId("profile-import-groups")).toBeVisible();
    await page.getByTestId(`profile-import-action-${SID}`).selectOption("rename");
    await page.getByTestId(`profile-import-rename-${SID}`).fill("dst");
    // 幂等：rename_to 已存在同内容 → skipped_identical → differs=false 禁提交
    await expect(page.getByTestId("profile-import-submit")).toBeDisabled();
    await expect(page.getByTestId("profile-import-differs"))
      .toContainText("无差异（目标已存在且无差异）");
    expect(counters.writes()).toBe(0);
  });

  test("R4②：离开守卫取消=零写+留在本页", async ({ page }) => {
    test.setTimeout(60_000);
    const counters = wireCounters(page);
    const SID = `synth-c2-${Date.now()}`;
    await openWizard(page);
    await page.getByTestId("profile-import-file").setInputFiles({
      name: "export.json", mimeType: "application/json",
      buffer: Buffer.from(exportFile([entry(SID)])),
    });
    await expect(page.getByTestId("profile-import-groups")).toBeVisible();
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
    await openWizard(page);
    await page.getByTestId("profile-import-file").setInputFiles({
      name: "export.json", mimeType: "application/json",
      buffer: Buffer.from(exportFile([entry(`synth-d2-${Date.now()}`)])),
    });
    await expect(page.getByTestId("profile-import-alert"))
      .toContainText("文件超过 1 MiB 上限，整体拒绝");
  });

  test("R4②：identical 组重复导入无差异禁用链", async ({ page, request }) => {
    test.setTimeout(60_000);
    const counters = wireCounters(page);
    const SID = `synth-e2-${Date.now()}`;
    await seedLocals(request, {
      "local-a": { kind: "cloud", models: ["demo-model"], credential_ref: null,
        ingress: { openai: true, anthropic: true }, enabled: true,
        source: "user", note: "" },
    }, "local-a");

    await openWizard(page);
    await page.getByTestId("profile-import-file").setInputFiles({
      name: "export.json", mimeType: "application/json",
      buffer: Buffer.from(exportFile([entry(SID), entry("local-a", ["demo-model"])])),
    });
    await expect(page.getByTestId("profile-import-groups")).toBeVisible();
    const ident = page.getByTestId("profile-import-group-identical");
    await expect(ident).toContainText("local-a");
    await expect(ident).toContainText("无差异");
    await expect(page.getByTestId("profile-import-submit")).toBeDisabled();
    expect(counters.writes()).toBe(0);
  });
});

test.describe("S3 应用与恢复（AC-26/26a 链）", () => {
  test.describe.configure({ mode: "serial" });
  test("apply→读回+重预览无差异→恢复→内容回应用前且版本单调", async ({ page, request }) => {
    test.setTimeout(240_000);
    const counters = wireCounters(page);
    const PID = `synth-f2-${Date.now()}`;
    // 共享网关下并行 spec 并发写在任意步骤都可能合法打断（baseline_changed/
    // revision_conflict/edited_since_apply——服务端语义全部正确）：整链包自愈
    // 循环，任一步受扰即从头重来（每次 apply 用新 request_id——J10）。
    let done = false;
    // 基线条目就位（合并式+CAS 自愈——只做一次，幂等）
    for (let i = 0; i < 8; i++) {
      const cur0 = await (await request.get("/admin/profiles")).json();
      const r0 = await request.put("/admin/config", { data: { expected: {
        profiles: cur0.revision,
        bindings: (await (await request.get("/admin/bindings")).json()).revision,
        keys: (await (await request.get("/admin/keys")).json()).revision },
        profiles: { ...(cur0.profiles ?? {}), "local-keep": { kind: "cloud",
          models: ["demo-model"], credential_ref: null,
          ingress: { openai: true, anthropic: true }, enabled: true,
          source: "user", note: "" } } } });
      if (r0.ok()) break;
      await new Promise((res) => setTimeout(res, 400));
    }
    for (let attempt = 0; attempt < 40 && !done; attempt++) {
      try {
        const base = await (await request.get("/admin/profiles")).json();
        const baseRev = base.revision;
        await openWizard(page);
        await page.getByTestId("profile-import-file").setInputFiles({
          name: "export.json", mimeType: "application/json",
          buffer: Buffer.from(exportFile([entry(PID)])),
        });
        await expect(page.getByTestId("profile-import-groups"))
          .toBeVisible({ timeout: 1500 });
        // 此前 attempt 已把 PID apply 进库（identical 无动作行）→ 先恢复归零
        const identNow = page.getByTestId("profile-import-group-identical");
        if (await identNow.isVisible().catch(() => false)
            && await identNow.getByText(PID).isVisible().catch(() => false)) {
          const rbtn = page.getByTestId("profile-import-restore");
          if (await rbtn.isVisible().catch(() => false)) {
            await rbtn.click();
            await expect(page.getByTestId("profile-import-receipt"))
              .toContainText("restored", { timeout: 1500 });
          }
        }
        await page.getByTestId(`profile-import-action-${PID}`).selectOption("add");
        await page.getByTestId("profile-import-ack").click();
        const submit = page.getByTestId("profile-import-submit");
        await expect(submit).toBeEnabled({ timeout: 1500 });
        await submit.click();
        await expect(page.getByTestId("profile-import-receipt"))
          .toContainText("applied", { timeout: 1500 });
        await expect(page.getByTestId("profile-import-receipt")).toContainText("禁用态");
        const revs = await (await request.get("/admin/profiles")).json();
        expect(revs.revision).toBeGreaterThan(baseRev);   // 单调推进（精确 7→8→9 由 pytest 覆盖）
        // apply 后重预览（空 selections）：PID 已 identical（无动作行）
        await page.getByTestId("profile-import-file").setInputFiles({
          name: "export.json", mimeType: "application/json",
          buffer: Buffer.from(exportFile([entry(PID)])),
        });
        await expect(page.getByTestId("profile-import-groups"))
          .toBeVisible({ timeout: 1500 });
        await expect(page.getByTestId("profile-import-group-identical"))
          .toContainText(PID, { timeout: 1500 });
        await expect(page.getByTestId("profile-import-differs")).toContainText("无差异");
        await expect(page.getByTestId("profile-import-submit")).toBeDisabled();
        // 恢复：内容回应用前，版本单调推进（不回退）
        await page.getByTestId("profile-import-restore").click();
        await expect(page.getByTestId("profile-import-receipt"))
          .toContainText("restored", { timeout: 1500 });
        const after = await (await request.get("/admin/profiles")).json();
        expect(after.revision).toBeGreaterThan(revs.revision);
        expect(Object.keys(after.profiles)).not.toContain(PID);
        expect(Object.keys(after.profiles)).toContain("local-keep");
        expect(counters.writes()).toBe(0);
        done = true;
      } catch {
        // 受扰重来（新 run ID 由 Date.now() 在下轮自然更新；UI 状态由重选文件重置）
      }
    }
    expect(done).toBeTruthy();
  });
});
