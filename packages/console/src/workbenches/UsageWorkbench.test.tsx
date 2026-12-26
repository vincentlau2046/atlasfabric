/* S7-⑤ 用量观测工作台（O5 设计 §3.5）：三窗联动（24H/今日/本月——day/month
 * 为本地自然窗语义）+ 余量卡片矩阵 + by_pool/by_model 双独立表（R-O5-6）+
 * 异常事件 + 请求行 pool_summary 轨迹展开；凭据门降级 → 钥匙面引导（S7-⑦）。 */
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setTelemetryKey } from "./telemetryKey";
import { UsageWorkbench } from "./UsageWorkbench";

beforeEach(() => window.history.replaceState(null, "", "#/usage"));

afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "#/usage");
  setTelemetryKey(null);
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const METRICS = (window: string, byPool = true) => ({
  window, from_ts: null, to_ts: "2026-12-12T00:00:00Z",
  totals: { requests: 20, errors: 2, error_rate: 0.1, tokens_in: 200, tokens_in_cached: 50, tokens_out: 120 },
  by_status: { "2xx": 18, "5xx": 2 },
  ...(byPool ? {
    by_pool: [{
      pool: "fabric-a", requests: 20, successes: 18, success_rate: 0.9,
      primary_direct: 15, fallbacks: 3, duration_p50_ms: 120, duration_p95_ms: 400,
      ttft_p50_ms: 90, tokens_in: 200, tokens_out: 120,
    }],
    by_pool_note: "by_pool 仅统计 pool_summary 在场的池路由请求",
    by_model: [
      { model: "lm-1", requests: 12, errors: 1, tokens_in: 120, tokens_in_cached: 30, tokens_out: 80,
        duration_sum_ms: 600, duration_p50_ms: 100, duration_p95_ms: 300, ttft_p50_ms: 80, ttft_p95_ms: 200 },
    ],
  } : {
    restricted_sections: ["by_pool", "by_model"],
  }),
});

const QUOTA = {
  generated_at: "2026-12-12T00:00:00Z", window_ttl_s: 60,
  providers: {
    "prov-a": { preset_id: "p", probe: { balance: "12.5（合成）" }, accounts: [] },
    codex: {
      preset_id: null, probe: null,
      accounts: [{ account_id: "acc-1", expired: false, window: { primary_used_percent: 42 } }],
    },
  },
  captures: [
    { provider: "prov-a", key: "k1", fields: { requests_remaining: 5 }, captured_at: "2026-12-12T00:00:00Z" },
  ],
};

const REQUEST_ROWS = {
  requests: [
    {
      ts: "2026-12-12T00:01:00+00:00", route: "/v1/chat/completions", status: 200,
      duration_ms: 150, request_bytes: 10, response_bytes: 20, ttft_ms: 80,
      tokens_in: 10, tokens_in_cached: 0, tokens_out: 5,
      model: "lm-1", upstream: "127.0.0.1:9301", provider: null, key_name: "k1",
      direction: "responses_native",
      pool_summary: {
        v: 1, pool: "fabric-a", protocol: "openai", requested_model: "lm-1",
        first_attempted: { candidate_id: "c1", provider: null, requested_model_id: "lm-1", actual_model_id: "lm-1" },
        final_target: { candidate_id: "c1", provider: null, requested_model_id: "lm-1", actual_model_id: "lm-1" },
        attempt_count: 2, retry_count: 1, fallback_count: 1, outcome: "ok",
        attempts: [
          { ordinal: 1, candidate_id: "c1", route: "local", status: 502, error: "upstream_error", committed: false, ok: false, admitted: true, duration_ms: 60, stream: false, ttft_ms: null, tokens_in: 0, tokens_out: 0, usage_known: false },
          { ordinal: 2, candidate_id: "c2", route: "cloud", status: 200, error: null, committed: true, ok: true, admitted: true, duration_ms: 90, stream: false, ttft_ms: 80, tokens_in: 10, tokens_out: 5, usage_known: true },
        ],
      },
    },
  ],
};

const SKELETON_ROWS: { requests: Record<string, unknown>[]; restricted_sections: string[] } = {
  requests: [{
    ts: "2026-12-12T00:01:00+00:00", route: "/v1/chat/completions", status: 200,
    duration_ms: 150, request_bytes: 10, response_bytes: 20, ttft_ms: 80,
    tokens_in: 10, tokens_in_cached: 0, tokens_out: 5,
  }],
  restricted_sections: ["requests.detail"],
};

const ANOMALIES_FULL = {
  events: [{ id: "e1", ts: "2026-12-12T00:02:00Z", category: "model", severity: "error",
    model: "lm-1", message: "engine health failing", status_code: null,
    possible_cause: "引擎进程失联", detail: null }],
  count: 1,
};

function stubAll(opts: { metrics?: unknown; requests?: unknown; anomalies?: unknown; costs?: unknown } = {}) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
    const path = url.pathname;
    if (path === "/api/metrics") return jsonResponse(opts.metrics ?? METRICS(url.searchParams.get("window") ?? "24h"));
    if (path === "/api/requests") return jsonResponse(opts.requests ?? REQUEST_ROWS);
    if (path === "/api/anomalies") return jsonResponse(opts.anomalies ?? ANOMALIES_FULL);
    if (path === "/api/metrics/costs") return jsonResponse(opts.costs ?? COSTS_DISABLED);
    if (path === "/admin/quota") return jsonResponse(QUOTA);
    if (path === "/admin/quota/refresh") return jsonResponse(QUOTA);
    return jsonResponse({}, 404);
  }));
}

// C3（0.1.59）成本聚合桩：synth-* 合成币种/金额（fixture 脱敏红线）。
const COSTS_DISABLED = {
  as_of: "2026-12-12T00:05:00Z", window: "24h",
  from: "2026-12-11T00:05:00Z", to: "2026-12-12T00:05:00Z",
  display_enabled: false,
  unpriced_count: 0, unknown_count: 0, missing_price_count: 0,
  unsupported_unit_count: 0, legacy_unattributed_requests: 2,
  coverage_incomplete: true, metering_failures_total: 0,
};

const COSTS_FULL = {
  ...COSTS_DISABLED,
  display_enabled: true,
  by_currency: [
    { provider: "prov-a", currency: "USD", estimated_amount: "0.002",
      estimated_count: 1, unknown_count: 0, missing_price_count: 0,
      unpriced_count: 0, unsupported_unit_count: 0,
      threshold: "0.002", status: "reached" },
    { provider: "prov-a", currency: "EUR", estimated_amount: "0.001",
      estimated_count: 1, unknown_count: 1, missing_price_count: 1,
      unpriced_count: 1, unsupported_unit_count: 0,
      threshold: "9", status: "incomplete" },
  ],
};

function renderBench() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><UsageWorkbench /></QueryClientProvider>);
}

describe("用量首页与排查", () => {
  it("受限时仍展示请求概况，并可从失败数下钻到最近请求", async () => {
    stubAll({
      metrics: METRICS("24h", false),
      requests: { requests: [...REQUEST_ROWS.requests, {
        ...REQUEST_ROWS.requests[0], status: 502, error: "upstream_error",
      }] },
    });
    const user = userEvent.setup();
    renderBench();
    const overview = await screen.findByRole("region", { name: "用量概况" });
    await waitFor(() => expect(overview).toHaveTextContent("90%"));
    expect(overview).toHaveTextContent("25%");
    expect(screen.getByTestId("requests-table")).not.toBeVisible();
    await user.click(screen.getByRole("button", { name: "查看最近失败请求" }));
    await waitFor(() => expect(window.location.hash).toContain("outcome=failed"));
    expect(screen.getByTestId("requests-table")).toBeVisible();
    expect(screen.getByTestId("requests-table")).toHaveTextContent("502");
    expect(screen.getByTestId("requests-table")).not.toHaveTextContent("200");
  });
});

describe("S7-⑤ 三窗联动", () => {
  it("24H/今日/本月分段切换（day/month 本地自然窗语义注明）", async () => {
    const windows: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      if (url.pathname === "/api/metrics") windows.push(url.searchParams.get("window") ?? "");
      return jsonResponse(METRICS(url.searchParams.get("window") ?? "24h"));
    }));
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("usage-window-seg");
    await user.click(screen.getByTestId("usage-win-day"));
    await user.click(screen.getByTestId("usage-win-month"));
    await waitFor(() => expect(windows).toContain("day"));
    expect(windows).toContain("month");
    expect(windows).toContain("24h");
    expect(screen.getByTestId("usage-window-note").textContent).toContain("自然窗");
  });
});

describe("S7-⑤ 双独立表（R-O5-6）", () => {
  it("by_pool（池聚合）与 by_model（物理落点）严格分表渲染", async () => {
    stubAll();
    renderBench();
    const pool = await screen.findByTestId("by-pool-table");
    await waitFor(() => {
      expect(pool.textContent).toContain("fabric-a");
      expect(pool.textContent).toContain("主力直达");
      expect(pool.textContent).toContain("15");       // primary_direct
      expect(pool.textContent).toContain("3");        // fallbacks
    });
    const model = screen.getByTestId("by-model-table");
    await waitFor(() => {
      expect(model.textContent).toContain("lm-1");
      expect(model.textContent).toContain("p95");
    });
    // 双表标题不得混同（严禁合并视图）
    expect(screen.getByTestId("by-pool-title").textContent).toContain("池聚合");
    expect(screen.getByTestId("by-model-title").textContent).toContain("物理");
  });

  it("受限降级（无钥匙）→ 双表降级引导 + 会话钥匙输入即解锁（Bearer 携带）", async () => {
    let auth: string | null = null;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      if (url.pathname === "/api/metrics") {
        auth = new Headers(init?.headers).get("Authorization");
        // 钥匙判定对齐网关：有效凭据 → 双表段解锁；无凭据 → restricted_sections
        return jsonResponse(auth ? METRICS(url.searchParams.get("window") ?? "24h") : METRICS("24h", false));
      }
      if (url.pathname === "/api/requests") return jsonResponse(REQUEST_ROWS);
      if (url.pathname === "/api/anomalies") return jsonResponse(ANOMALIES_FULL);
      if (url.pathname === "/admin/quota") return jsonResponse(QUOTA);
      return jsonResponse({}, 404);
    }));
    const user = userEvent.setup();
    renderBench();
    const degraded = await screen.findByTestId("usage-degraded");
    expect(degraded.textContent).toContain("接入钥匙后可见");
    // 钥匙面：内存会话输入
    await user.click(screen.getByRole("button", { name: "输入会话钥匙" }));
    await user.type(screen.getByTestId("usage-key-input"), "sk-af-session");
    await user.click(screen.getByTestId("usage-key-apply"));
    await waitFor(() => expect(auth).toBe("Bearer sk-af-session"));
    await waitFor(() => expect(screen.queryByTestId("usage-degraded")).toBeNull());
    expect(screen.getByTestId("by-pool-table").textContent).toContain("fabric-a");
  });
});

describe("S7-⑤ 余量卡片矩阵", () => {
  it("探针余额/OAuth 窗口/头捕获告警卡 + 一键刷新", async () => {
    const posts: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      if (url.pathname === "/admin/quota/refresh" && init?.method === "POST") posts.push(url.pathname);
      if (url.pathname === "/admin/quota" && init?.method === "POST") posts.push(url.pathname);
      if (url.pathname === "/admin/quota/refresh") return jsonResponse(QUOTA);
      if (url.pathname === "/admin/quota") return jsonResponse(QUOTA);
      if (url.pathname === "/api/metrics") return jsonResponse(METRICS("24h"));
      if (url.pathname === "/api/requests") return jsonResponse(REQUEST_ROWS);
      if (url.pathname === "/api/anomalies") return jsonResponse(ANOMALIES_FULL);
      return jsonResponse({}, 404);
    }));
    const user = userEvent.setup();
    renderBench();
    const cards = await screen.findByTestId("quota-cards");
    await waitFor(() => {
      expect(cards.textContent).toContain("prov-a");
      expect(cards.textContent).toContain("12.5（合成）");
      expect(cards.textContent).toContain("acc-1");
      expect(cards.textContent).toContain("42");      // OAuth 5h 窗已用
    });
    expect(screen.getByTestId("quota-refresh")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "成本与余量" }));
    await user.click(screen.getByTestId("quota-refresh"));
    await waitFor(() => expect(posts).toContain("/admin/quota/refresh"));
  });
});

describe("S7-⑤ 异常与请求轨迹", () => {
  it("请求行展开 pool_summary 逐跳轨迹；无凭据骨架行不展开", async () => {
    // S3e-2 白名单骨架形：无 pool_summary 字段 → 无展开控件（不给无效交互）
    stubAll();
    const user = userEvent.setup();
    renderBench();
    const table = await screen.findByTestId("requests-table");
    await waitFor(() => expect(table.textContent).toContain("/v1/chat/completions"));
    await user.click(screen.getByRole("button", { name: "请求排查" }));
    await user.click(screen.getByTestId("request-row-expand-0"));
    const traj = await screen.findByTestId("request-trajectory-0");
    expect(traj.textContent).toContain("fabric-a");
    expect(traj.textContent).toContain("c1");
    expect(traj.textContent).toContain("c2");
    expect(screen.getByRole("list", { name: "实际尝试" }).children).toHaveLength(2);
    expect(traj.textContent).toContain("兜底 1");   // 兜底轨迹
  });

  it("无凭据骨架行（S3e-2 白名单形）→ 无展开控件", async () => {
    stubAll({ requests: SKELETON_ROWS });
    renderBench();
    const table = await screen.findByTestId("requests-table");
    await waitFor(() => expect(table.textContent).toContain("/v1/chat/completions"));
    expect(screen.queryByTestId("request-row-expand-0")).toBeNull();
  });

  it("异常事件渲染（受限骨架安全：无自由文本列也不炸）", async () => {
    stubAll({
      anomalies: { events: [{ id: "e1", ts: "2026-12-12T00:02:00Z", category: "model", severity: "error", status_code: null }], count: 1 },
    });
    renderBench();
    const list = await screen.findByTestId("anomaly-list");
    await waitFor(() => expect(list.textContent).toContain("model"));
  });
});


/* ── Q08 T2：四态+归属核对呈现（0.1.43） ── */
describe("Q08 UsageWorkbench 四态", () => {
  it("统计已就绪：phase=统计已就绪；请求表带 direction 与物理模型列", async () => {
    stubAll();
    renderBench();
    await screen.findByTestId("usage-phase");
    await waitFor(() => expect(screen.getByTestId("usage-phase")).toHaveTextContent("统计已就绪"));
    const table = screen.getByTestId("requests-table");
    expect(table.textContent).toContain("Responses 原生");
    expect(table.textContent).toContain("lm-1");
    expect(table.textContent).toContain("方向");
  });

  it("空数据 ≠ 需钥匙：requests=0 → 空数据注记（明细照常可见）", async () => {
    stubAll({ metrics: { window: "24h", from_ts: null, to_ts: "t",
      totals: { requests: 0, errors: 0, error_rate: 0, tokens_in: 0,
                tokens_in_cached: 0, tokens_out: 0, p50_ms: 0, p95_ms: 0,
                ttft_p50_ms: null, ttft_samples: 0 },
      by_status: { "2xx": 0 } } });
    renderBench();
    await waitFor(() => expect(screen.getByTestId("usage-phase")).toHaveTextContent("空数据"));
    expect(screen.getByTestId("usage-empty-note").textContent).toContain("非权限问题");
  });

  it("请求失败：metrics 500 → 请求失败卡", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/api/metrics") return jsonResponse({ error: "x" }, 500);
      if (path === "/api/requests") return jsonResponse(REQUEST_ROWS);
      if (path === "/admin/quota") return jsonResponse(QUOTA);
      if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
      if (path === "/admin/anomalies") return jsonResponse([]);
      return jsonResponse({}, 404);
    }));
    renderBench();
    await waitFor(() => expect(screen.getByTestId("usage-phase")).toHaveTextContent("请求失败"));
    expect(screen.getByTestId("usage-metrics-error")).toBeInTheDocument();
  });

  it("余额依据标注：探针卡与脚注（无单价不折算实付）", async () => {
    stubAll();
    renderBench();
    const cards = await screen.findByTestId("quota-cards");
    await waitFor(() => expect(cards.textContent).toContain("依据=上游探针"));   // 等 quota 数据稳态
    expect(screen.getByText(/不折算实付金额/)).toBeInTheDocument();
  });
});

describe("C3 成本核对（FR-20，0.1.59）", () => {
  it("成本深链打开对应可见分区", async () => {
    window.history.replaceState(null, "", "#/usage?cost_window=7d");
    stubAll({ costs: COSTS_FULL });
    renderBench();
    const week = await screen.findByTestId("usage-cost-win-7d");
    expect(week).toBeVisible();
    expect(week).toHaveAttribute("aria-pressed", "true");
  });

  it("display_enabled=true 渲染分币种金额/四态/分原因计数（合成数据）", async () => {
    stubAll({ costs: COSTS_FULL });
    renderBench();
    await screen.findByTestId("usage-cost-table");
    const row0 = screen.getByTestId("usage-cost-row-0").textContent ?? "";
    expect(row0).toContain("prov-a");
    expect(row0).toContain("0.002");           // 金额字符串形直显
    expect(row0).toContain("已达阈值");          // reached
    const row1 = screen.getByTestId("usage-cost-row-1").textContent ?? "";
    expect(row1).toContain("证据不足");          // incomplete
    expect(row1).toContain("1/1/1");           // 未知/缺价/未定价 分原因计数
    const note = screen.getByTestId("usage-costs-note").textContent ?? "";
    expect(note).toContain("未归属旧行 2 笔");
  });

  it("display_enabled=false 隐藏金额组（C3-B：仅展示开关，不影响 API/token 预警）", async () => {
    stubAll({});   // 默认 COSTS_DISABLED
    renderBench();
    await screen.findByTestId("usage-costs-note");
    expect(screen.queryByTestId("usage-cost-table")).toBeNull();
    expect(screen.getByTestId("usage-costs-note").textContent).toContain("成本展示未开启");
  });

  it("受限态（by_currency 门内段）→ 钥匙引导，不渲染组表（裁决 ③）", async () => {
    stubAll({ costs: { ...COSTS_FULL, display_enabled: true,
      by_currency: undefined, restricted_sections: ["by_currency"] } });
    renderBench();
    // note 三分支同 testid（加载态即渲染 display-off 分支）——等数据到达
    await waitFor(() =>
      expect(screen.getByTestId("usage-costs-note").textContent).toContain("需钥匙"));
    expect(screen.queryByTestId("usage-cost-table")).toBeNull();
  });

  it("成本窗口独立三段 {24h,7d,30d}（FR-20 滚动窗，与顶部自然窗段分离）", async () => {
    const seen: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      if (url.pathname === "/api/metrics/costs") seen.push(url.searchParams.get("window") ?? "");
      if (url.pathname === "/api/metrics") return jsonResponse(METRICS("24h"));
      if (url.pathname === "/api/requests") return jsonResponse(REQUEST_ROWS);
      if (url.pathname === "/api/anomalies") return jsonResponse(ANOMALIES_FULL);
      return jsonResponse(QUOTA);
    }));
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("usage-cost-window-seg");
    await user.click(screen.getByRole("button", { name: "成本与余量" }));
    await user.click(screen.getByTestId("usage-cost-win-7d"));
    await waitFor(() => expect(seen).toContain("7d"));
    expect(seen).toContain("24h");
  });
});

// W2-1（FR-22/AC-22）：outcome 筛选——实际尝试区只发既有读面，failed=error 列。
describe("W2 outcome 筛选", () => {
  it("仅失败：过滤出 error/status>=400 行（URL 同步 outcome=failed）", async () => {
    stubAll();
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("usage-outcome-seg");
    await user.click(screen.getByRole("button", { name: "请求排查" }));
    await user.click(screen.getByTestId("usage-outcome-failed"));
    await waitFor(() =>
      expect(window.location.hash).toContain("outcome=failed"));
    // REQUEST_ROWS 单行 status=200 无 error → 全部被滤掉 → 空表提示
    expect(screen.getByText("最近记录中没有失败请求。")).toBeInTheDocument();
    await user.click(screen.getByTestId("usage-outcome-clear"));
    await waitFor(() =>
      expect(window.location.hash).not.toContain("outcome"));
  });
});

// W2 续件 O1（Mac 终审 Important）：迟到覆盖不变量**行为钉**——慢 window=day
// 响应在用户切回 24h 后才 resolve，视图仍显 24h 数据（keyed query 结构保证
// 的行为级取证；判据表 usage 行放行条件）。
describe("W2 续件 O1 迟到覆盖不变量", () => {
  it("慢 day 响应迟到 resolve → 视图仍 24h 数据（keyed query 行为钉）", async () => {
    let resolveDay: ((v: unknown) => void) | null = null;
    const dayPromise = () => new Promise((resolve) => { resolveDay = resolve; });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      if (url.pathname === "/api/metrics") {
        if (url.searchParams.get("window") === "day") {
          return dayPromise().then(() => jsonResponse({
            ...METRICS("day"), totals: { requests: 99999, errors: 0, error_rate: 0, tokens_in: 99999, tokens_in_cached: 0, tokens_out: 0 },
            by_pool: [{ pool: "fabric-a", requests: 99999, successes: 99999, success_rate: 1, primary_direct: 0, fallbacks: 0, duration_p50_ms: 0, duration_p95_ms: 0, ttft_p50_ms: 0, tokens_in: 99999, tokens_out: 0 }],
          }));
        }
        return jsonResponse({ ...METRICS("24h"), totals: { requests: 12345, errors: 0, error_rate: 0, tokens_in: 12345, tokens_in_cached: 0, tokens_out: 0 },
          by_pool: [{ pool: "fabric-a", requests: 12345, successes: 12345, success_rate: 1, primary_direct: 0, fallbacks: 0, duration_p50_ms: 0, duration_p95_ms: 0, ttft_p50_ms: 0, tokens_in: 12345, tokens_out: 0 }] });
      }
      if (url.pathname === "/api/requests") return jsonResponse({ requests: [] });
      if (url.pathname === "/api/anomalies") return jsonResponse(ANOMALIES_FULL);
      if (url.pathname === "/api/metrics/costs") return jsonResponse(COSTS_DISABLED);
      return jsonResponse(QUOTA);
    }));
    const user = userEvent.setup();
    renderBench();
    await screen.findAllByText("12,345");            // 24h 数据在位
    await user.click(screen.getByTestId("usage-win-day"));   // 切 day（慢挂起）
    await waitFor(() => expect(resolveDay).not.toBeNull());  // day 请求确已挂起（resolver 已捕获）——防迟到场景空转（Mac 终审 Minor：原在 actDayResolve 后恒真）
    await user.click(screen.getByTestId("usage-win-24h"));   // 切回 24h
    await screen.findAllByText("12,345");            // 24h 数据恢复在位
    actDayResolve();                              // 迟到的 day 响应此刻 resolve
    function actDayResolve() { resolveDay?.(undefined); }
    await new Promise((r) => setTimeout(r, 50));  // 让迟到响应写缓存
    expect(screen.getAllByText("12,345").length).toBeGreaterThan(0);   // 视图仍 24h 数据
    expect(screen.queryByText("99,999")).toBeNull();          // 未被迟到响应覆盖
  });
});
