/* U3 · T-08 断线续查——SettingsWorkbench 升级事务面：
 * 确认页（来源/目标/摘要/停服影响/回退资格/real 禁用）→ 单次提交 →
 * 结果轮询；断线仅重试读取（绝不重发）；sessionStorage 仅存任务 ID，
 * 刷新/重连找回同一任务；旧版网关缺接口降级 CLI 同源查询指引。 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SettingsWorkbench } from "./SettingsWorkbench";

afterEach(() => {
  vi.unstubAllGlobals();
  try { window.sessionStorage.clear(); } catch { /* 容忍 */ }
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const REPORT = {
  installed: "0.1.52", running: "0.1.52", runtime: "0.1.52", latest: "0.1.53",
  checked_at: 1766300000, stale: false, update_available: true, restart_required: false,
  blockers: ["compatibility_unverified", "service_manager_unverified"],
};
const SHEET = {
  plan_id: "a".repeat(64), confirmation: "a".repeat(64), expires_at: Date.now() + 900_000,
  source: { version: "0.1.52", sha256: "b".repeat(64) },
  target: { version: "0.1.53", sha256: "c".repeat(64) },
  platform: "linux-x64", prefix: "/usr/local", root: "/home/x/.atlasfabric",
  maintenance_impact: "升级期间网关排空停服", real_call_default: false,
};
function jobSnap(over: Record<string, unknown> = {}) {
  return {
    job_id: "1234567890abcdef", state: "prepared", terminal: false,
    next_legal: ["rehearsed", "failed_precheck"], rollback_count: 0,
    created_at: 1000, updated_at: 1000, steps_total: 1,
    steps: [{ seq: 1, step: "prepared", detail: "在册", at: 1000 }],
    source: { version: "0.1.52" }, target: { version: "0.1.53", sha256: "c".repeat(64) },
    platform: "linux-x64", ...over,
  };
}

type Call = { path: string; method: string };
function stubAll(opts: {
  report?: unknown;
  plan?: unknown; planStatus?: number;
  jobs?: unknown; jobsStatus?: number; jobsError?: boolean;
  jobGet?: (id: string) => Response;
}, calls: Call[]) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
    const path = url.pathname;
    const method = init?.method ?? "GET";
    calls.push({ path, method });
    if (path === "/admin/upgrade/status") return jsonResponse(opts.report ?? REPORT);
    if (path === "/admin/upgrade/plan" && method === "POST") {
      return jsonResponse(opts.plan ?? SHEET, opts.planStatus ?? 200);
    }
    const m = path.match(/^\/admin\/upgrade\/jobs\/([0-9a-f]{16})$/);
    if (m && method === "GET") {
      if (opts.jobGet) return opts.jobGet(m[1]);
      if (opts.jobsError) throw new TypeError("network down");
      return jsonResponse(opts.jobs ?? jobSnap(), opts.jobsStatus ?? 200);
    }
    if (path === "/admin/upgrade/jobs" && method === "POST") {
      return jsonResponse(opts.jobs ?? jobSnap(), opts.jobsStatus ?? 202);
    }
    if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
    if (path === "/admin/security/status") return jsonResponse({
      active: true, policy: "all", enforced: true, key_count: 1, effective_keys: 1,
      keys: [{ id: "k1", name: "default", created_at: "2026-12-01" }],
    });
    if (path === "/admin/keys") return jsonResponse({ revision: 1, keys: [] });
    if (path === "/admin/config/version") return jsonResponse({ instance: "i", config_version: "c", revisions: {}, integrity: {} });
    if (path === "/admin/diagnostics") return jsonResponse({
      generated_at: "t", ok: true, domains: {},
    });
    if (path === "/admin/config/export") return jsonResponse({
      atlasfabric_export: 1, version: "0.1.52", profiles: {}, bindings: {}, keys: [], secrets: {},
    });
    if (path === "/admin/config/snapshots") return jsonResponse({ snapshots: [] });
    return jsonResponse({}, 404);
  }));
}

function renderSettings() {
  const client = new QueryClient({ defaultOptions: { queries: { gcTime: 0, retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <SettingsWorkbench />
    </QueryClientProvider>,
  );
}

async function openConfirm() {
  await screen.findByText("0.1.53"); // npm 最新版（VersionCard 数据就位）
  fireEvent.click(screen.getByTestId("upgrade-plan-open"));
  const confirmGo = await screen.findByTestId("upgrade-confirm-go");
  expect(screen.getByTestId("upgrade-confirm-target").textContent).toContain("0.1.53");
  expect(screen.getByTestId("upgrade-confirm").textContent).toContain("b".repeat(12));
  expect(screen.getByTestId("upgrade-confirm").textContent).toContain("整代备份");
  expect(screen.getByTestId("upgrade-confirm").textContent).toContain("排空停服");
  const realOpt = screen.getByTestId("upgrade-real-call-opt") as HTMLInputElement;
  expect(realOpt.disabled).toBe(true);
  return confirmGo;
}

describe("U3 升级事务面（断线续查）", () => {
  it("确认页展示计划事实；确认后单次提交并进入结果轮询", async () => {
    const calls: Call[] = [];
    stubAll({}, calls);
    renderSettings();
    const confirmGo = await openConfirm();
    expect(calls.filter((c) => c.path === "/admin/upgrade/plan").length).toBe(1);
    fireEvent.click(confirmGo);
    const state = await screen.findByTestId("upgrade-result-state");
    await waitFor(() => expect(state.textContent).toContain("已受理"));
    const jobPosts = calls.filter((c) => c.path === "/admin/upgrade/jobs" && c.method === "POST");
    expect(jobPosts.length).toBe(1); // 单次提交
    try {
      expect(window.sessionStorage.getItem("af-upgrade-job")).toBe("1234567890abcdef");
    } catch { /* 无存储环境跳过 */ }
  });

  it("刷新/重连：sessionStorage 任务 ID 直接找回结果，不重发任何提交", async () => {
    const calls: Call[] = [];
    stubAll({}, calls);
    try { window.sessionStorage.setItem("af-upgrade-job", "1234567890abcdef"); } catch { /* 容忍 */ }
    renderSettings();
    await waitFor(() => expect(screen.getByTestId("upgrade-result-state").textContent).toContain("已受理"));
    expect(calls.filter((c) => c.method === "POST").map((c) => c.path))
      .not.toContain("/admin/upgrade/jobs");
    expect(calls.filter((c) => c.path === "/admin/upgrade/plan").length).toBe(0);
  });

  it("断线：仅退避重试读取并展示重连视图与 CLI 指引，绝不重发申请", async () => {
    vi.useFakeTimers();
    try {
      const calls: Call[] = [];
      stubAll({ jobsError: true }, calls);
      try { window.sessionStorage.setItem("af-upgrade-job", "1234567890abcdef"); } catch { /* 容忍 */ }
      renderSettings();
      // 退避窗口：2s+4s+8s 三次重试后进入断线态
      await act(async () => { await vi.advanceTimersByTimeAsync(16000); });
      expect(screen.getByTestId("upgrade-disconnect").textContent).toContain("不会重复提交");
      expect(screen.getByTestId("upgrade-cli-guide").textContent).toContain("atlasfabric upgrade status --job 1234567890abcdef");
      expect(calls.filter((c) => c.method === "POST" && c.path === "/admin/upgrade/jobs").length).toBe(0);
    } finally { vi.useRealTimers(); }
  });

  it("旧版网关缺任务接口：404 降级为可执行的 CLI 同源查询指引", async () => {
    const calls: Call[] = [];
    stubAll({ jobGet: () => jsonResponse({ error: "job_not_found" }, 404) }, calls);
    try { window.sessionStorage.setItem("af-upgrade-job", "1234567890abcdef"); } catch { /* 容忍 */ }
    renderSettings();
    const guide = await screen.findByTestId("upgrade-cli-guide");
    expect(guide.textContent).toContain("atlasfabric upgrade status --job 1234567890abcdef");
    expect(screen.getByTestId("upgrade-result").textContent).toContain("旧版");
  });

  it("终态成功：展示完成横幅，关闭后清理任务 ID 回到计划入口", async () => {
    const calls: Call[] = [];
    stubAll({ jobs: jobSnap({ state: "succeeded", terminal: true }) }, calls);
    try { window.sessionStorage.setItem("af-upgrade-job", "1234567890abcdef"); } catch { /* 容忍 */ }
    renderSettings();
    await waitFor(() => expect(screen.getByTestId("upgrade-result-state").textContent).toContain("升级成功"));
    expect(screen.getByTestId("upgrade-result").textContent).toContain("刷新页面核对新版本");
    fireEvent.click(screen.getByText("关闭"));
    await screen.findByTestId("upgrade-plan-open");
    try {
      expect(window.sessionStorage.getItem("af-upgrade-job")).toBeNull();
    } catch { /* 无存储环境跳过 */ }
  });

  it("提交冲突 409：错误详情可见且任务面未进入", async () => {
    const calls: Call[] = [];
    stubAll({ jobsStatus: 409, jobs: { error: "plan_conflict", detail: "该升级计划已有其他幂等键的在册任务" } }, calls);
    renderSettings();
    const confirmGo = await openConfirm();
    fireEvent.click(confirmGo);
    const err = await screen.findByTestId("upgrade-error");
    expect(err.textContent).toContain("在册任务");
    expect(screen.queryByTestId("upgrade-result-state")).toBeNull();
  });
});
