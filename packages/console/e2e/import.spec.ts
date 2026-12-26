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
  // 共享网关：spec 内串行；S3 链对并发写敏感——自愈循环只兜外部 spec 偶发扰
  test.describe.configure({ mode: "serial" });

  // R5 诚实化：仅这些明确并发/环境性拒码允许有界重试；断言失败立即抛
  const TRANSIENT = new Set(["baseline_changed", "revision_conflict",
    "backup_unavailable", "preview_expired", "maintenance", "edited_since_apply"]);

  // 并发拒信号采集：apply/restore 4xx 响应体的 error 码（有界重试仅认这些）
  function wireImportErrors(page: import("@playwright/test").Page): {
    last: () => string; reset: () => void;
  } {
    let last = "";
    page.on("response", async (res) => {
      const u = res.url();
      if (res.status() < 400) return;
      if (!u.includes("/admin/config/import/apply")
          && !u.includes("/admin/config/import/restore")) return;
      try { last = (JSON.parse(await res.text()) as { error?: string }).error ?? ""; }
      catch { last = ""; }
    });
    return { last: () => last, reset: () => { last = ""; } };
  }

  // R1 回归前置：有池形态（快照 metadata 未登记 pools 的覆盖判定）。
  // 只要求「池表非空」不绑定条目：全量跑时 pools.spec 的 fixture 恒在=零写入
  // （其 seed 是内容严格相等+单写者契约，任何 import 侧 PUT 都会搅动）；
  // 仅 import 单跑冷 root（池表空）才种一次。UI 编辑链会规范化池条目，
  // 故常驻专属池不可行（2026-12-26 两轮实发）。
  const seedPools = async (request: import("@playwright/test").APIRequestContext):
    Promise<void> => {
    const cur0 = await (await request.get("/admin/pools")).json();
    if (Object.keys(cur0.pools ?? {}).length > 0) return;
    for (let i = 0; i < 8; i++) {
      const cur = await (await request.get("/admin/pools")).json();
      const r = await request.put("/admin/pools", { data: {
        expected_revision: cur.revision,
        pools: { "fabric-e2e": { enabled: true,
          strategy: "priority_failover", allowed_locations: ["cloud"],
          allow_cross_location: false, max_attempts: 3, deadline_ms: 60000,
          candidates: [] } } } });
      if (r.ok()) return;
      if (r.status() !== 409) throw new Error(`pools seed failed status=${r.status()}`);
      await new Promise((res) => setTimeout(res, 400));
    }
    throw new Error("pools seed failed (CAS 超界)");
  };

  // 带诚实重试的 UI 应用：preview→add→ack→submit；仅 TRANSIENT 拒码重试，其余抛
  async function applyViaWizard(
    page: import("@playwright/test").Page,
    errs: { last: () => string; reset: () => void },
    id: string, file: Buffer,
  ): Promise<void> {
    for (let a = 0; a < 8; a++) {
      errs.reset();
      await openWizard(page);
      await page.getByTestId("profile-import-file").setInputFiles({
        name: "export.json", mimeType: "application/json", buffer: file });
      await expect(page.getByTestId("profile-import-groups"))
        .toBeVisible({ timeout: 2500 });
      await page.getByTestId(`profile-import-action-${id}`).selectOption("add");
      await page.getByTestId("profile-import-ack").click();
      const submit = page.getByTestId("profile-import-submit");
      await expect(submit).toBeEnabled({ timeout: 2500 });
      await submit.click();
      try {
        await expect(page.getByTestId("profile-import-receipt"))
          .toContainText("applied", { timeout: 8000 });
        return;
      } catch {
        if (!TRANSIENT.has(errs.last())) {
          throw new Error(`apply 非并发拒绝：${errs.last() || "无错误码"}`);
        }
      }
    }
    throw new Error("apply 并发拒绝超界（8 次）");
  }

  test("apply→读回+重预览无差异→恢复→内容回应用前且版本单调", async ({ page, request }) => {
    test.setTimeout(240_000);
    const counters = wireCounters(page);
    const errs = wireImportErrors(page);
    const w = test.info().parallelIndex;
    await seedPools(request);
    // 基线条目就位（合并式+CAS 自愈，一次）
    await seedLocals(request, { "local-keep": { kind: "cloud",
      models: ["demo-model"], credential_ref: null,
      ingress: { openai: true, anthropic: true }, enabled: true,
      source: "user", note: "" } }, "local-keep");

    let done = false;
    let appliedRev = 0;
    let attemptId = "";
    for (let attempt = 0; attempt < 4 && !done; attempt++) {
      // 每 attempt 全新 ID：失败 attempt 的半途产物不污染后续 attempt
      attemptId = `synth-f2-${w}-${Date.now()}`;
      const file = Buffer.from(exportFile([entry(attemptId)]));
      // —— 应用段（诚实有界重试）——
      await applyViaWizard(page, errs, attemptId, file);
      // 成功回执旁不得挂错误警报（过期 selections 重放回归守卫）
      await expect(page.getByTestId("profile-import-alert")).not.toBeVisible();
      const revs = await (await request.get("/admin/profiles")).json();
      appliedRev = revs.revision;
      expect(Object.keys(revs.profiles ?? {})).toContain(attemptId);  // 实际写入
      // —— 读回段：重预览无差异（确定性，裸断言）——
      await page.getByTestId("profile-import-file").setInputFiles({
        name: "export.json", mimeType: "application/json", buffer: file });
      await expect(page.getByTestId("profile-import-groups")).toBeVisible();
      await expect(page.getByTestId("profile-import-group-identical")).toContainText(attemptId);
      await expect(page.getByTestId("profile-import-differs")).toContainText("无差异");
      await expect(page.getByTestId("profile-import-submit")).toBeDisabled();
      // —— 恢复段：并发扰（他人 seed PUT）→ edited_since_apply 拒码 → 换新 ID 重来 ——
      errs.reset();
      try {
        await page.getByTestId("profile-import-restore").click();
        await expect(page.getByTestId("profile-import-receipt"))
          .toContainText("restored", { timeout: 8000 });
      } catch {
        if (!TRANSIENT.has(errs.last())) {
          throw new Error(`restore 非并发拒绝：${errs.last() || "无错误码"}`);
        }
        continue;  // 重 apply 刷新恢复点基线（恢复点=最近一次 apply 快照）
      }
      done = true;
    }
    expect(done).toBeTruthy();
    const after = await (await request.get("/admin/profiles")).json();
    expect(after.revision).toBeGreaterThan(appliedRev);       // 版本单调推进
    expect(Object.keys(after.profiles)).not.toContain(attemptId);  // 内容回应用前
    expect(Object.keys(after.profiles)).toContain("local-keep");
    expect(counters.writes()).toBe(0);
  });

  test("AC-26：预览后并发写 409 零覆盖", async ({ page, request }) => {
    test.setTimeout(60_000);
    const counters = wireCounters(page);
    const SID = `synth-g2-${test.info().parallelIndex}-${Date.now()}`;
    await seedPools(request);
    await seedLocals(request, { "anchor-g": { kind: "cloud",
      models: ["demo-model"], credential_ref: null,
      ingress: { openai: true, anthropic: true }, enabled: true,
      source: "user", note: "" } }, "anchor-g");
    await openWizard(page);
    await page.getByTestId("profile-import-file").setInputFiles({
      name: "export.json", mimeType: "application/json",
      buffer: Buffer.from(exportFile([entry(SID)])) });
    await expect(page.getByTestId("profile-import-groups")).toBeVisible();
    // 等选择变更触发的重预览响应落定——组件基线就此定格；此后写入必踩旧基线
    // （否则 ack 间隙组件重预览刷新基线，apply 合法成功，409 场景假阴性）
    const lastPreview = page.waitForResponse((r) =>
      r.url().includes("/admin/config/import/preview")
      && r.request().method() === "POST");
    await page.getByTestId(`profile-import-action-${SID}`).selectOption("add");
    await lastPreview;
    await page.getByTestId("profile-import-ack").click();
    // 并发写（revision 推进）后 apply → 拒绝且零覆盖。
    // 写者必须 run 内唯一：固定 ID 在持久 root 上是内容零变化 PUT，
    // revision/digest 不动 → 无基线漂移 → 409 场景假阴性（2026-12-26 实发）
    const cwId = `concurrent-g-${test.info().parallelIndex}-${Date.now()}`;
    await seedLocals(request, { [cwId]: { kind: "cloud",
      models: ["demo-model"], credential_ref: null,
      ingress: { openai: true, anthropic: true }, enabled: true,
      source: "user", note: "" } }, cwId);
    const before = await (await request.get("/admin/profiles")).json();
    await page.getByTestId("profile-import-submit").click();
    await expect(page.getByTestId("profile-import-alert"))
      .toContainText(/应用被拒|并发编辑/);
    const after = await (await request.get("/admin/profiles")).json();
    expect(after.revision).toBeGreaterThanOrEqual(before.revision);
    expect(Object.keys(after.profiles)).not.toContain(SID);   // 零覆盖
    expect(counters.writes()).toBe(0);
  });

  test("AC-26：恢复前编辑（profiles）409——恢复零写", async ({ page, request }) => {
    test.setTimeout(90_000);
    const counters = wireCounters(page);
    const errs = wireImportErrors(page);
    const SID = `synth-h2-${test.info().parallelIndex}-${Date.now()}`;
    await seedPools(request);
    await seedLocals(request, { "anchor-h": { kind: "cloud",
      models: ["demo-model"], credential_ref: null,
      ingress: { openai: true, anthropic: true }, enabled: true,
      source: "user", note: "" } }, "anchor-h");
    // 应用 SID（诚实重试）
    await applyViaWizard(page, errs, SID,
      Buffer.from(exportFile([entry(SID)])));
    // 恢复前编辑 profiles（digest 变化）→ 恢复 409 零写
    await seedLocals(request, { "anchor-h": { kind: "cloud",
      models: ["demo-model"], credential_ref: null,
      ingress: { openai: true, anthropic: true }, enabled: true,
      source: "user", note: "post-apply-edit" } }, "anchor-h");
    await page.getByTestId("profile-import-restore").click();
    await expect(page.getByTestId("profile-import-alert")).toContainText("已被编辑");
    const after = await (await request.get("/admin/profiles")).json();
    expect(Object.keys(after.profiles)).toContain(SID);       // 恢复零写
    expect(counters.writes()).toBe(0);
  });
});
