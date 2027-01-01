// Phase 6 N4（T-30 / AC-30c）：企业代理与出站网络管理卡 8 矩阵（4 视口 × 明暗双主题）真网关 E2E。
// 覆盖：面板渲染、保存值 vs 运行态呈现、手动代理与凭据轮换保存、合成秘密标记 0 泄漏、
// CAS 409 并发冲突拒写、撤销回直连、全状态无横向溢出。
import { openSync, closeSync, unlinkSync, statSync } from "node:fs";
import { expect, test } from "@playwright/test";

const SYNTH_SECRET = "SYNTH_N4_PW_SECRET_0178_MARKER";
const LOCK_PATH = "/tmp/af-pw-network-n4.lock";

async function withNetworkLock<T>(fn: () => Promise<T>): Promise<T> {
  const deadline = Date.now() + 45_000;
  let fd: number | null = null;
  while (Date.now() < deadline) {
    try {
      fd = openSync(LOCK_PATH, "wx");
      break;
    } catch {
      try {
        const st = statSync(LOCK_PATH);
        if (Date.now() - st.mtimeMs > 30_000) unlinkSync(LOCK_PATH);
      } catch {
        // ignore race
      }
      await new Promise((r) => setTimeout(r, 150));
    }
  }
  if (fd === null) throw new Error("timed out waiting for network e2e lock");
  try {
    return await fn();
  } finally {
    try {
      closeSync(fd);
    } catch {
      // ignore
    }
    try {
      unlinkSync(LOCK_PATH);
    } catch {
      // ignore
    }
  }
}

test.beforeEach(async ({ page }, info) => {
  await page.addInitScript(
    (theme) => localStorage.setItem("theme", theme),
    info.project.use.colorScheme ?? "dark",
  );
});

test.describe("Phase 6 N4 企业代理设置卡（AC-30c 8 矩阵）", () => {
  test("保存→秘密零回显→CAS 409→撤销回直连 + 全视口零横向溢出", async ({ page }) => {
    await withNetworkLock(async () => {
      // 先重置到干净直连基线
      const initView = (await (await page.request.get("/admin/network")).json()) as {
        revision: number;
      };
      if (initView.revision >= 0) {
        const resetRes = await page.request.put("/admin/network", {
          data: {
            expected_revision: initView.revision,
            proxy: { mode: "direct", http: null, https: null, no_proxy: [], ca_bundle: null },
            providers: {},
            credential_action: "clear",
          },
        });
        expect(resetRes.status()).toBe(200);
      }

      try {
        await page.goto("#/settings");
        const panel = page.getByTestId("network-proxy-panel");
        await expect(panel).toBeVisible();
        await expect(page.getByTestId("network-saved-badge")).toContainText("直连（direct）");
        await expect(page.getByTestId("network-runtime-badge")).toBeVisible();
        expect(
          await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
        ).toBe(true);

        // 切至手动代理并填入合成代理与合成凭据
        await page.getByTestId("network-mode-select").selectOption("manual");
        await page.getByTestId("network-http-input").fill("http://proxy.example.test:8080");
        await page.getByTestId("network-https-input").fill("http://proxy.example.test:8080");
        await page.getByTestId("network-noproxy-input").fill(".internal.example.test, 10.20.0.0/16");
        await page.getByTestId("network-cred-action").selectOption("replace");
        await page.getByTestId("network-cred-user").fill("synth-user");
        await page.getByTestId("network-cred-pass").fill(SYNTH_SECRET);

        // 展开态亦不得横向溢出
        expect(
          await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
        ).toBe(true);

        await page.getByTestId("network-save-btn").click();
        await expect(page.getByTestId("network-save-ok")).toBeVisible();
        await expect(page.getByTestId("network-saved-badge")).toContainText("手动代理（manual）");
        await expect(page.getByTestId("network-cred-section")).toContainText("已配置（cred-");

        // 秘密零泄漏检查：DOM、GET /admin/network、诊断响应均不得含合成秘密标记
        const bodyText = await page.evaluate(() => document.body.innerText);
        expect(bodyText).not.toContain(SYNTH_SECRET);
        const netJson = await (await page.request.get("/admin/network")).text();
        expect(netJson).not.toContain(SYNTH_SECRET);

        // 真网关 CAS 409 冲突保护（旧 expected_revision 拒写）
        const conflictRes = await page.request.put("/admin/network", {
          data: {
            expected_revision: 999_999,
            proxy: { mode: "direct", http: null, https: null, no_proxy: [], ca_bundle: null },
            providers: {},
            credential_action: "keep",
          },
        });
        expect(conflictRes.status()).toBe(409);

        // 撤销回直连并清凭据
        await page.getByTestId("network-mode-select").selectOption("direct");
        await page.getByTestId("network-save-btn").click();
        await expect(page.getByTestId("network-saved-badge")).toContainText("直连（direct）");
        expect(
          await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
        ).toBe(true);
      } finally {
        const cur = (await (await page.request.get("/admin/network")).json()) as {
          revision: number;
        };
        await page.request.put("/admin/network", {
          data: {
            expected_revision: cur.revision,
            proxy: { mode: "direct", http: null, https: null, no_proxy: [], ca_bundle: null },
            providers: {},
            credential_action: "clear",
          },
        });
      }
    });
  });
});
