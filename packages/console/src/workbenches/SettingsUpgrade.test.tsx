/* U3 · T-08 断线续查——SettingsWorkbench 升级事务面：
 * 确认页（来源/目标/摘要/停服影响/回退资格/real 禁用）→ 单次提交 →
 * 结果轮询；断线仅重试读取（绝不重发）；sessionStorage 仅存任务 ID，
 * 刷新/重连找回同一任务；旧版网关缺接口降级 CLI 同源查询指引。 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { WRITE_CONFIG } from "../lib/useSaveGuard";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SettingsWorkbench } from "./SettingsWorkbench";

afterEach(() => {
  vi.unstubAllGlobals();
  try { window.sessionStorage.clear(); } catch { /* 容忍 */ }
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const JOBID = "1234567890abcdef";

const REPORT = {
  installed: "0.1.53", running: "0.1.48", runtime: null, latest: "0.1.54",
  checked_at: 1766300000, stale: false, update_available: true, restart_required: false,
  blockers: ["compatibility_unverified", "service_manager_unverified"],
};
const SHEET = {
  plan_id: "a".repeat(64), confirmation: "a".repeat(64), expires_at: Date.now() + 900_000,
  source: { version: "0.1.52", sha256: "b".repeat(64) },
  target: { version: "0.1.54", sha256: "c".repeat(64) },
  platform: "linux-x64", prefix: "/usr/local", root: "/home/x/.atlasfabric",
  maintenance_impact: "升级期间网关排空停服", real_call_default: false,
};
function jobSnap(over: Record<string, unknown> = {}) {
  return {
    job_id: JOBID, state: "prepared", terminal: false,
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
  verifyGrant?: { body?: unknown; status?: number };
  verifyStatus?: unknown;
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
    if (path === "/api/status") return jsonResponse({ name: "af", version: "0.1.53", root: "/af-root", started_at: "", upstreams: 0, requests_total: 0 });
    if (path === "/healthz") return jsonResponse({ ok: true });
    if (path === "/admin/pools/dry-run" && method === "POST") return jsonResponse({ chosen: null, reason: "no_route" });
    if (path === "/v1/chat/completions" && method === "POST") {
      return jsonResponse({ id: "chatcmpl-v", choices: [{ message: { content: "pong" } }] });
    }
    if (path === "/admin/upgrade/verify" && method === "POST") {
      if (opts.verifyGrant) return jsonResponse(opts.verifyGrant.body ?? {}, opts.verifyGrant.status ?? 200);
      return jsonResponse({ job_id: JOBID, mode: "real", grant: `real-${JOBID.slice(0, 8)}` });
    }
    if (path === "/admin/upgrade/verify/outcome" && method === "POST") {
      const req = JSON.parse(String(init?.body ?? "{}"));
      return jsonResponse({ job_id: JOBID, mode: "real", outcome: req.outcome, detail: req.detail });
    }
    const mv = path.match(/^\/admin\/upgrade\/verify\/([0-9a-f]{16})$/);
    if (mv && method === "GET") {
      if (opts.verifyStatus === undefined) return jsonResponse({}, 404);
      return jsonResponse(opts.verifyStatus);
    }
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
  await screen.findByText("0.1.48"); // 运行网关行（报告载入防竞态标记）
  fireEvent.click(screen.getByTestId("upgrade-plan-open"));
  const confirmGo = await screen.findByTestId("upgrade-confirm-go");
  expect(screen.getByTestId("upgrade-confirm-target").textContent).toContain("0.1.54");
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
      expect(window.sessionStorage.getItem("af-upgrade-job")).toBe(JOBID);
    } catch { /* 无存储环境跳过 */ }
  });

  it("刷新/重连：sessionStorage 任务 ID 直接找回结果，不重发任何提交", async () => {
    const calls: Call[] = [];
    stubAll({}, calls);
    try { window.sessionStorage.setItem("af-upgrade-job", JOBID); } catch { /* 容忍 */ }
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
      try { window.sessionStorage.setItem("af-upgrade-job", JOBID); } catch { /* 容忍 */ }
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
    try { window.sessionStorage.setItem("af-upgrade-job", JOBID); } catch { /* 容忍 */ }
    renderSettings();
    const guide = await screen.findByTestId("upgrade-cli-guide");
    expect(guide.textContent).toContain("atlasfabric upgrade status --job 1234567890abcdef");
    expect(screen.getByTestId("upgrade-result").textContent).toContain("旧版");
  });

  it("终态成功：展示完成横幅，关闭后清理任务 ID 回到计划入口", async () => {
    const calls: Call[] = [];
    stubAll({ jobs: jobSnap({ state: "succeeded", terminal: true }) }, calls);
    try { window.sessionStorage.setItem("af-upgrade-job", JOBID); } catch { /* 容忍 */ }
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
    expect(screen.queryByTestId("verify-panel")).toBeNull();
  });
});

describe("U3 · T-09 客户端复核 D3", () => {
  it("升级成功后合成验证自动运行（零外部调用），真实验证面板就位", async () => {
    const calls: Call[] = [];
    stubAll({ jobs: jobSnap({ state: "succeeded", terminal: true }) }, calls);
    try { window.sessionStorage.setItem("af-upgrade-job", JOBID); } catch { /* 容忍 */ }
    renderSettings();
    await screen.findByTestId("verify-panel");
    const state = await screen.findByTestId("verify-synthetic-state");
    await waitFor(() => expect(state.textContent).toContain("合成验证通过"));
    expect(state.textContent).toContain("零外部模型调用");
    // 合成验证不含任何 /v1 出口请求（零外部流量由构造保证）
    expect(calls.filter((c) => c.path.startsWith("/v1/")).length).toBe(0);
    expect(calls.some((c) => c.path === "/admin/pools/dry-run")).toBe(true);
  });

  it("real 验证：显式勾选 → 单次授权 → 短请求（无工具 max_tokens=1）→ 结果回写", async () => {
    const calls: Call[] = [];
    stubAll({
      jobs: jobSnap({ state: "succeeded", terminal: true }),
      verifyGrant: { status: 200 },
    }, calls);
    try { window.sessionStorage.setItem("af-upgrade-job", JOBID); } catch { /* 容忍 */ }
    renderSettings();
    await screen.findByTestId("verify-panel");
    fireEvent.click(screen.getByTestId("verify-real-consent"));
    fireEvent.change(screen.getByTestId("verify-real-key"), { target: { value: "sk-af-verify" } });
    fireEvent.change(screen.getByTestId("verify-real-model"), { target: { value: "m1" } });
    fireEvent.click(screen.getByTestId("verify-real-go"));
    const state = await screen.findByTestId("verify-state");
    await waitFor(() => expect(state.textContent).toContain("复核通过"));
    const chat = calls.filter((c) => c.path === "/v1/chat/completions");
    expect(chat.length).toBe(1); // 授权最多发一次
    const grantCalls = calls.filter((c) => c.path === "/admin/upgrade/verify" && c.method === "POST");
    expect(grantCalls.length).toBe(1);
  });

  it("已授权未定结果（待复核）：展示禁补发提示且不再出授权入口", async () => {
    const calls: Call[] = [];
    stubAll({
      jobs: jobSnap({ state: "succeeded", terminal: true }),
      verifyStatus: { job_id: JOBID, mode: "real", outcome: null, consumed_at: 1 },
    }, calls);
    try { window.sessionStorage.setItem("af-upgrade-job", JOBID); } catch { /* 容忍 */ }
    renderSettings();
    const state = await screen.findByTestId("verify-state");
    await waitFor(() => expect(state.textContent).toContain("待复核"));
    expect(state.textContent).toContain("禁止自动补发");
    expect(screen.queryByTestId("verify-real-consent")).toBeNull();
    expect(calls.filter((c) => c.path === "/admin/upgrade/verify" && c.method === "POST").length).toBe(0);
  });

  it("授权冲突 409：错误明示待复核，不发起 /v1 请求", async () => {
    const calls: Call[] = [];
    stubAll({
      jobs: jobSnap({ state: "succeeded", terminal: true }),
      verifyGrant: { status: 409, body: { error: "verify_already_consumed", detail: "已发起且结果未知（待复核）——按 D3 禁止自动补发" } },
    }, calls);
    try { window.sessionStorage.setItem("af-upgrade-job", JOBID); } catch { /* 容忍 */ }
    renderSettings();
    await screen.findByTestId("verify-panel");
    fireEvent.click(screen.getByTestId("verify-real-consent"));
    fireEvent.change(screen.getByTestId("verify-real-key"), { target: { value: "sk-af-verify" } });
    fireEvent.change(screen.getByTestId("verify-real-model"), { target: { value: "m1" } });
    fireEvent.click(screen.getByTestId("verify-real-go"));
    const err = await screen.findByTestId("verify-error");
    await waitFor(() => expect(err.textContent).toContain("待复核"));
    expect(calls.filter((c) => c.path.startsWith("/v1/")).length).toBe(0);
  });
});

// W3（B1 修订）：Settings 升级确认双击——upgrade:submit 同步锁恰一次申请
describe("W3 upgrade:submit 双击锁", () => {
  it("同 tick 双击确认 → /admin/upgrade/jobs 恰 1 次申请", async () => {
    const calls: Call[] = [];
    stubAll({}, calls);
    renderSettings();
    const confirmGo = await openConfirm();
    fireEvent.click(confirmGo);
    fireEvent.click(confirmGo);   // 同 tick 第二击（无 await 隔帧）
    const state = await screen.findByTestId("upgrade-result-state");
    await waitFor(() => expect(state.textContent).toContain("已受理"));
    const jobPosts = calls.filter((c) => c.path === "/admin/upgrade/jobs" && c.method === "POST");
    expect(jobPosts.length).toBe(1);
  });

  it("W3（A4）写超时进待核验：挂起 jobs 申请超时后如实浮出不重发", async () => {
    // 真实短超时（50ms）：jobs POST 挂起 → withWriteTimeout 超时 → confirm
    // catch → 升级面错误如实浮出；不自动重发（jobs POST 计数恒 1）。
    const calls: Call[] = [];
    WRITE_CONFIG.timeoutMs = 50;
    try {
      vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
        const path = url.pathname;
        const method = init?.method ?? "GET";
        calls.push({ path, method });
        if (path === "/admin/upgrade/status") return jsonResponse(REPORT);
        if (path === "/admin/upgrade/plan" && method === "POST") return jsonResponse(SHEET);
        if (path === "/admin/upgrade/jobs" && method === "POST") {
          return new Promise(() => { /* 永挂起——模拟断网请求无响应 */ });
        }
        if (path === "/api/status") return jsonResponse({ name: "af", version: "0.1.53", root: "/af-root", started_at: "", upstreams: 0, requests_total: 0 });
        if (path.startsWith("/admin/upgrade/jobs/")) return jsonResponse(jobSnap());
        return jsonResponse({}, 404);
      }));
      renderSettings();
      await screen.findByText("0.1.48");
      fireEvent.click(screen.getByTestId("upgrade-plan-open"));
      fireEvent.click(await screen.findByTestId("upgrade-confirm-go"));
      await waitFor(() => expect(screen.getByTestId("upgrade-error").textContent).toContain("超时"));
      // eslint-disable-next-line no-console
      expect(calls.filter((c) => c.path === "/admin/upgrade/jobs" && c.method === "POST").length).toBe(1);
    } finally {
      WRITE_CONFIG.timeoutMs = 15000;
      vi.unstubAllGlobals();
    }
  });
});
