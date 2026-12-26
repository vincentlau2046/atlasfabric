/* R3（0.1.56，FR-15/FR-17 控制台面）：
 * - UsageWorkbench 轨迹展开：关联号/当时代次/候选顺序（跳过/受阻/尝试）/
 *   重试等待/切换原因（固定码→人话）/总耗时/截断标志；旧记录缺字段显
 *   「历史未记录」，禁止用当前配置补算；代次差异如实标注（当前 revision
 *   来自 /admin/pools）。
 * - PoolsWorkbench 预览面（dry-run）：预览时间/当时代次标注 + 候选排序/
 *   排除理由人话；旧网关缺省（可选字段兼容）。 */
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { setTelemetryKey } from "./telemetryKey";
import { UsageWorkbench } from "./UsageWorkbench";
import { PoolsWorkbench } from "./PoolsWorkbench";

afterEach(() => {
  vi.unstubAllGlobals();
  setTelemetryKey(null);
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const METRICS = {
  window: "24h", from_ts: null, to_ts: "2026-12-12T00:00:00Z",
  totals: { requests: 1, errors: 0, error_rate: 0, tokens_in: 10, tokens_in_cached: 0, tokens_out: 5 },
  by_status: { "2xx": 1 },
  by_pool: [], by_model: [],
};

/** R3 全量新键轨迹行（主案例形：A 跳过 / B 尝试切换 / C 成功）。 */
const TRAJECTORY_ROW = {
  id: 42,
  ts: "2026-12-12T00:01:00+00:00", route: "/v1/chat/completions", status: 200,
  duration_ms: 150, request_bytes: 10, response_bytes: 20, ttft_ms: 80,
  tokens_in: 10, tokens_in_cached: 0, tokens_out: 5,
  model: "lm-1", upstream: "pool:c3", provider: null, key_name: "k1",
  direction: "chat",
  pool_summary: {
    v: 1, pool: "fabric-a", protocol: "openai", requested_model: "lm-1",
    config_revision: 3,
    first_attempted: { candidate_id: "c2", provider: null, requested_model_id: "lm-1", actual_model_id: "lm-1" },
    final_target: { candidate_id: "c3", provider: null, requested_model_id: "lm-1", actual_model_id: "lm-1" },
    attempt_count: 2, retry_count: 0, fallback_count: 1, outcome: "ok",
    candidate_order: [
      { candidate_id: "c1", disposition: "skipped", reason: "cooldown" },
      { candidate_id: "c2", disposition: "attempted", reason: null },
      { candidate_id: "c3", disposition: "attempted", reason: null },
    ],
    retry_wait_ms: 0, total_elapsed_ms: 123.4, truncated: false, attempts_total: 2,
    request_id: 42,
    attempts: [
      { ordinal: 1, candidate_id: "c2", route: "cloud", status: 429, error: "upstream_429", committed: false, ok: false, admitted: true, duration_ms: 30, wait_ms: 0, switch: null },
      { ordinal: 2, candidate_id: "c3", route: "cloud", status: 200, error: null, committed: true, ok: true, admitted: true, duration_ms: 90, ttft_ms: 80, tokens_in: 10, tokens_out: 5, usage_known: true, wait_ms: 0, switch: "prev_rate_limited" },
    ],
  },
};

/** 旧记录（0.1.55 网关写入）：无 R3 附加键。 */
const LEGACY_ROW = {
  ts: "2026-12-11T00:01:00+00:00", route: "/v1/messages", status: 200,
  duration_ms: 90, request_bytes: 10, response_bytes: 20, ttft_ms: 70,
  tokens_in: 3, tokens_in_cached: 0, tokens_out: 2,
  model: "lm-1", upstream: "pool:c1", provider: null, key_name: "k1",
  pool_summary: {
    v: 1, pool: "fabric-a", protocol: "anthropic", requested_model: "lm-1",
    first_attempted: { candidate_id: "c1", provider: null, requested_model_id: "lm-1", actual_model_id: "lm-1" },
    final_target: { candidate_id: "c1", provider: null, requested_model_id: "lm-1", actual_model_id: "lm-1" },
    attempt_count: 1, retry_count: 0, fallback_count: 0, outcome: "ok",
    attempts: [
      { ordinal: 1, candidate_id: "c1", route: "cloud", status: 200, error: null, committed: true, ok: true, admitted: true, duration_ms: 80 },
    ],
  },
};

function stubUsage(opts: { rows?: unknown[]; poolsRevision?: number } = {}) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
    const path = url.pathname;
    if (path === "/api/metrics") return jsonResponse(METRICS);
    if (path === "/api/requests") return jsonResponse({ requests: opts.rows ?? [TRAJECTORY_ROW] });
    if (path === "/api/anomalies") return jsonResponse({ events: [] });
    if (path === "/admin/quota") return jsonResponse({ generated_at: null, providers: {}, captures: [] });
    if (path === "/admin/pools") return jsonResponse({ revision: opts.poolsRevision ?? 3, pools: {} });
    return jsonResponse({}, 404);
  }));
}

function renderUsage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><UsageWorkbench /></QueryClientProvider>);
}

describe("R3 · UsageWorkbench 轨迹详情（FR-15）", () => {
  it("展开显示关联号/当时代次/候选顺序（跳过/尝试）/切换原因/总耗时", async () => {
    stubUsage();
    const user = userEvent.setup();
    renderUsage();
    await user.click(screen.getByRole("button", { name: "请求排查" }));
    await screen.findByTestId("requests-table");
    await user.click(await screen.findByTestId("request-row-expand-0"));
    const traj = screen.getByTestId("request-trajectory-0");
    expect(traj.textContent).toContain("关联号 #42");
    expect(traj.textContent).toContain("当时代次 3");
    expect(traj.textContent).toContain("总耗时 123ms");
    // 候选顺序：A 跳过（冷却）/ B、C 已尝试
    expect(screen.getByTestId("request-cand-0-0").textContent).toContain("c1 · 跳过");
    expect(screen.getByTestId("request-cand-0-0").textContent).toContain("cooldown");
    expect(screen.getByTestId("request-cand-0-1").textContent).toContain("c2 · 已尝试");
    // 切换原因固定码 → 人话
    expect(traj.textContent).toContain("切换原因 前候选限流切换");
  });

  it("代次差异如实标注（当前 revision 与摘要当时代次不一致）", async () => {
    stubUsage({ poolsRevision: 9 });
    const user = userEvent.setup();
    renderUsage();
    await user.click(screen.getByRole("button", { name: "请求排查" }));
    await screen.findByTestId("requests-table");
    await user.click(await screen.findByTestId("request-row-expand-0"));
    const traj = screen.getByTestId("request-trajectory-0");
    expect(traj.textContent).toContain("当时代次 3（当前 9，配置已变化）");
  });

  it("旧记录缺 R3 字段显「历史未记录」，不用当前配置补算", async () => {
    stubUsage({ rows: [LEGACY_ROW] });
    const user = userEvent.setup();
    renderUsage();
    await user.click(screen.getByRole("button", { name: "请求排查" }));
    await screen.findByTestId("requests-table");
    await user.click(await screen.findByTestId("request-row-expand-0"));
    const traj = screen.getByTestId("request-trajectory-0");
    expect(traj.textContent).toContain("关联号 #历史未记录");
    expect(traj.textContent).toContain("当时代次 历史未记录");
    expect(traj.textContent).toContain("候选顺序（当时）历史未记录");
    expect(traj.textContent).toContain("等待 历史未记录");
    expect(traj.textContent).toContain("切换原因 历史未记录");
  });

  it("截断标志：truncated 行如实标注记录前跳数", async () => {
    const truncated = JSON.parse(JSON.stringify(TRAJECTORY_ROW)) as typeof TRAJECTORY_ROW;
    truncated.pool_summary = {
      ...truncated.pool_summary,
      truncated: true, attempts_total: 80,
      attempts: (truncated.pool_summary.attempts ?? []).slice(0, 1),
    };
    stubUsage({ rows: [truncated] });
    const user = userEvent.setup();
    renderUsage();
    await user.click(screen.getByRole("button", { name: "请求排查" }));
    await screen.findByTestId("requests-table");
    await user.click(await screen.findByTestId("request-row-expand-0"));
    expect(screen.getByTestId("request-trajectory-0").textContent)
      .toContain("轨迹已截断（记录前 80 跳，显示前 1 跳）");
  });
});

/* ── PoolsWorkbench 预览面 ── */

const POOLS_VIEW = {
  revision: 7,
  pools: {
    "fabric-a": {
      enabled: true, strategy: "priority_failover",
      allowed_locations: ["cloud"], allow_cross_location: false,
      max_attempts: 3, deadline_ms: 60000,
      candidates: [{ id: "c1", priority: 1, kind: "cloud", provider: "prov-a", model_id: "lm-1" }],
    },
  },
};
const CATALOG = { revision: 0, catalog: {} };

function stubPools(opts: { dryRun?: unknown } = {}) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
    const path = url.pathname;
    const method = init?.method ?? "GET";
    if (path === "/admin/pools" && method === "GET") return jsonResponse(POOLS_VIEW);
    if (path === "/admin/pools/catalog") return jsonResponse(CATALOG);
    if (path === "/admin/pools/status") return jsonResponse({ pools: {} });
    if (path === "/admin/pools/dry-run") return jsonResponse(opts.dryRun ?? null);
    if (path === "/admin/pools/real-test") return jsonResponse({ status: "error", detail: "stub" });
    if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
    return jsonResponse({}, 404);
  }));
}

function renderPools() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><PoolsWorkbench /></QueryClientProvider>);
}

describe("R3 · PoolsWorkbench 预览面（dry-run 标注 + 候选排序）", () => {
  it("预览时间/当时代次标注 + 候选排序与排除理由人话", async () => {
    stubPools({
      dryRun: {
        pool: "fabric-a", chosen: { id: "c2" }, error: null,
        ordered: [{ id: "c2" }], compatible_count: 1,
        previewed_at: "2026-12-22T12:00:00+00:00", config_revision: 7,
        decisions: [
          { candidate_id: "c1", included: false, reason: "cooldown" },
          { candidate_id: "c2", included: true, reason: "ok" },
        ],
      },
    });
    const user = userEvent.setup();
    renderPools();
    await screen.findByTestId("sb-row-fabric-a");
    await user.click(screen.getByTestId("sb-orchestrate-fabric-a"));
    await user.click(screen.getByTestId("orch-dryrun-fabric-a"));
    const meta = await screen.findByTestId("dryrun-preview-meta");
    expect(meta.textContent).toContain("预览于 2026-12-22T12:00:00+00:00");
    expect(meta.textContent).toContain("代次 7");
    expect(meta.textContent).toContain("零副作用");
    const order = screen.getByTestId("dryrun-preview-order");
    expect(screen.getByTestId("dryrun-cand-c1").textContent).toContain("排除");
    expect(screen.getByTestId("dryrun-cand-c1").textContent).toContain("冷却中");
    expect(screen.getByTestId("dryrun-cand-c2").textContent).toContain("入选");
    expect(order.textContent).toContain("就绪");
  });

  it("旧网关缺 previewed_at/config_revision → 显示 —（可选字段兼容）", async () => {
    stubPools({
      dryRun: {
        pool: "fabric-a", chosen: { id: "c1" }, error: null,
        ordered: [{ id: "c1" }], compatible_count: 1,
        decisions: [{ candidate_id: "c1", included: true, reason: "ok" }],
      },
    });
    const user = userEvent.setup();
    renderPools();
    await screen.findByTestId("sb-row-fabric-a");
    await user.click(screen.getByTestId("sb-orchestrate-fabric-a"));
    await user.click(screen.getByTestId("orch-dryrun-fabric-a"));
    const meta = await screen.findByTestId("dryrun-preview-meta");
    expect(meta.textContent).toContain("预览于 — · 代次 —");
    await waitFor(() => expect(screen.getByTestId("dryrun-cand-c1")).toBeInTheDocument());
  });
});
