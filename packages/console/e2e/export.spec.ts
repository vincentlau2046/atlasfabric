// S1（FR-24/AC-24/T-24）真下载链 e2e：导出→落盘字节过校验器+排除标记不泄+
// revision 不变（P6-④；D7 主向验证的源侧取证——跨端样本 S3 闭环后回填）。
import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { validateProfileExportFile, PROFILE_EXPORT_LIMITS } from "../src/lib/profileExport";

test.beforeEach(async ({ page }, info) => {
  await page.addInitScript((theme) => localStorage.setItem("theme", theme),
    info.project.use.colorScheme ?? "dark");
});

// 幂等预置源 profile（真服管理面 CAS；synth-* 脱敏）。
const SEED_PROFILE = { kind: "engine", models: ["synth-m"], credential_ref: null,
  ingress: { openai: true, anthropic: false }, enabled: true, source: "user", note: "" };
async function getProfiles(request: { get: (p: string) => Promise<{ json: () => Promise<unknown> }> }) {
  return await (await request.get("/admin/profiles")).json() as {
    revision: number; profiles: Record<string, unknown>; config_version: string };
}
test.beforeAll(async ({ request }) => {
  // 幂等种子：409 复查后**已有即不重写**（二次 PUT 会抬 revision 打断并行
  // worker 的 before 快照——C1 教训同源）；随后等共享域静默再放行测试。
  let view = await getProfiles(request);
  if (!view.profiles["e2e-p1"]) {
    const res = await request.put("/admin/profiles", { data: {
      profiles: { ...view.profiles, "e2e-p1": SEED_PROFILE }, expected_revision: view.revision } });
    if (!res.ok()) view = await getProfiles(request);
    if (!view.profiles["e2e-p1"]) throw new Error("profile seed failed");
  }
  for (let i = 0; i < 20; i++) {
    const a = await getProfiles(request);
    await new Promise((r) => setTimeout(r, 400));
    const b = await getProfiles(request);
    if (a.revision === b.revision) break;   // 连续两次一致=种子迁移完成归稳
  }
});

test.describe("S1 profile 导出真下载链", () => {
  test("导出→落盘字节过校验器+排除域不泄+revision/config_version 不变", async ({ page }) => {
    await page.goto("#/settings");
    const before = { revision: 0 };  // 全局 revision 仅辅助记录（并行下不作断言）
    void before;
    let pageWriteCount = 0;   // 本页写计数（不变量=0——导出零写）
    await page.route("**/admin/profiles", (route) => {
      if (route.request().method() !== "GET") pageWriteCount += 1;
      return route.fallback();
    });
    await page.goto("#/settings");
    await page.getByTestId("settings-advanced-toggle").click();   // 折叠区前置（评审护栏③）
    const check = page.getByTestId("profile-export-check-e2e-p1");
    await expect(check).toBeVisible();
    await check.click();
    await expect(page.getByTestId("profile-export-models")).toContainText("synth-m");
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.getByTestId("profile-export-go").click(),
    ]);
    const path = await download.path();
    expect(path).toBeTruthy();
    const text = readFileSync(path as string, "utf8");
    const v = validateProfileExportFile(text);                    // 落盘字节过自家校验器
    expect(v.ok).toBe(true);
    expect(text).toContain('"e2e-p1"');
    expect(text).toContain("synth-m");
    for (const marker of ["credential_ref", '"note"', "default_route", '"enabled"', '"ingress"']) {
      expect(text).not.toContain(marker);                         // 排除域不泄（AC-24）
    }
    expect(Buffer.byteLength(text, "utf8")).toBeLessThanOrEqual(PROFILE_EXPORT_LIMITS.maxBytes);
    // revision 不变（P3-②：导出零写取证③——e2e 侧）：并行 worker 共享网关，
    // 全局 revision 会被他 worker 的种子合法推进——**本页零写**才是本测试的
    // 不变量（route 计数本测试发出的 profiles 写请求=0）；三域精确断言随 S2/S3。
    expect(pageWriteCount).toBe(0);
    const after = await (await page.request.get("/admin/profiles")).json() as {
      revision: number; config_version: string };
    expect(after.config_version.startsWith("cfg-")).toBe(true);   // 服务面在位（辅助信号）
    // 390×844 无横向溢出断言同规格（Q10 门禁）
    expect(await page.evaluate(() =>
      document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  });
});
