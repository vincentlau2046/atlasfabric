import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { MonitorReportResponse } from "../../api/usage";
import { UsagePanel } from "./UsagePanel";

/* legacy usage.js（D2 用量页）行为契约逐一锚定（P2 槽位6）：
 * - 一个报告窗口驱动整页：report + device_power 两路都落定才渲染；
 *   report 失败 → 整页失效（上一窗口数据不挂新窗口名下）；power 失败
 *   单独降级（不拖垮整页）；M1 同窗在途去重（30s 兜底）；seq 丢迟到响应；
 * - KPI 语义：无计价证据 → 「未计价」不冒认 ¥0；partial → 下界标注；
 *   cache_share 分母无数据 → 「暂无数据」不画 0%；加载态 → 「—」占位；
 * - 趋势：本地/云堆叠（unknown 不入图，另作覆盖说明）；7d 4 桶/组合成日图；
 * - 模型分解：location=unknown 不进表（2026-11-29 裁决）；
 * - 客户端分解：unknown=待认领（识别按钮 data-claim="unknown"，委托
 *   legacy monitor.js）；unidentified=历史（只标注）；iff-agents-changed
 *   → 强制重取（在途报告是认领前快照）；
 * - 电费卡：来源/覆盖区间披露（与报告窗口错位）；缺测桶如实标注；
 *   云费与电费单列不求和。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

afterEach(() => {
  vi.unstubAllGlobals();
  delete (window as { store?: unknown }).store;
  delete (window as { tabRenderers?: unknown }).tabRenderers;
});

const T = 1700000000; // 2023-11-14 UTC 桶起点

function bucket(start: number, local: number, cloud: number, unknown = 0) {
  return {
    bucket_start: start, bucket_end: start + 3600,
    requests: local + cloud + unknown, success: local + cloud,
    tokens_in: (local + cloud) * 10, tokens_out: (local + cloud) * 5,
    local: { requests: local, tokens_in: local * 10, tokens_out: local * 5, tokens_in_cached: 0, cost: 0, priced: false },
    cloud: { requests: cloud, tokens_in: cloud * 10, tokens_out: cloud * 5, tokens_in_cached: 0, cost: 0, priced: false },
    unknown: { requests: unknown, tokens_in: unknown * 10, tokens_out: unknown * 5, tokens_in_cached: 0, cost: 0, priced: false },
  };
}

const REPORT_OK: MonitorReportResponse = {
  window: "24h", scope: "all", since: T, until: T + 86400, collected_at: T,
  coverage: { rows_scanned: 5, pool_summary_rows: 0, truncated: false },
  totals: {
    requests: 5, success: 4, success_rate: 0.8, tokens_in: 100, tokens_out: 50,
    tokens_in_cached: 25, usage_unknown_rows: 2,
    cost_estimate: 0.5, cost_coverage: "priced", cache_share: 0.25,
  },
  models: [
    { model: "m-local", location: "local", provider: null, requests: 3, success: 3, success_rate: 1,
      tokens_in: 60, tokens_out: 30, tokens_in_cached: 10, cache_share: 0.1667,
      cost_estimate: 0.2, cost_coverage: "priced", p50_ttft_ms: 120.4, p95_ttft_ms: 300.6 },
    { model: "m-cloud", location: "cloud", provider: "deepseek", requests: 2, success: 1, success_rate: 0.5,
      tokens_in: 40, tokens_out: 20, tokens_in_cached: 15, cache_share: 0.375,
      cost_estimate: 0.3, cost_coverage: "partial", p50_ttft_ms: 200, p95_ttft_ms: null },
    { model: null, location: "unknown", provider: null, requests: 2, success: 0, success_rate: 0,
      tokens_in: 20, tokens_out: 0, tokens_in_cached: 0, cache_share: null,
      cost_estimate: null, cost_coverage: "unpriced", p50_ttft_ms: null, p95_ttft_ms: null },
  ],
  agents: [
    { agent: "claude-code", requests: 4, success: 4, success_rate: 1, tokens_in: 80, tokens_out: 40,
      tokens_in_cached: 25, cache_share: 0.3125, cost_estimate: 0.4, cost_coverage: "priced",
      p50_ttft_ms: 130, p95_ttft_ms: 310 },
    { agent: "unknown", requests: 2, success: 0, success_rate: 0, tokens_in: 20, tokens_out: 0,
      tokens_in_cached: 0, cache_share: null, cost_estimate: null, cost_coverage: "unpriced",
      p50_ttft_ms: null, p95_ttft_ms: null },
    { agent: "unidentified", requests: 1, success: 0, success_rate: 0, tokens_in: 10, tokens_out: 0,
      tokens_in_cached: 0, cache_share: null, cost_estimate: null, cost_coverage: "unpriced",
      p50_ttft_ms: null, p95_ttft_ms: null },
  ],
  series: [bucket(T, 2, 1, 2), bucket(T + 3600, 1, 1, 0)],
  pools: [], errors: [],
};

const POWER_OK = {
  gran: "day", price_yuan_per_kwh: 1,
  buckets: [
    { t: T, avg_w: null, kwh: 0, cum_kwh: 0, cum_yuan: 0 },
    { t: T + 86400, avg_w: 90, kwh: 2.5, cum_kwh: 2.5, cum_yuan: 2.5 },
  ],
  totals: { kwh: 2.5, yuan: 2.5, avg_w: 90, count: 60 },
  available: true, stream: "aggregate",
};

type Route = (path: string, init?: RequestInit) => Response | Promise<Response>;

function fetchRouter(route: Route) {
  return vi.fn(async (url: string | URL, init?: RequestInit) => {
    const path = typeof url === "string" ? url : url.pathname + url.search;
    return route(path, init);
  });
}

function stubStore() {
  vi.stubGlobal("store", {
    get: () => ({}),
    on: () => {},
    isGroupActive: () => true,
    forceRefresh: vi.fn(),
  });
}

function okRouter(report = REPORT_OK, power: unknown = POWER_OK) {
  return fetchRouter((path) => {
    if (path === "/api/monitor-report?window=24h&scope=all") return jsonResponse(report);
    if (path === "/api/monitor-report?window=1h&scope=all") return jsonResponse(report);
    if (path === "/api/monitor-report?window=7d&scope=all") return jsonResponse(report);
    if (path === "/api/monitor-report?window=30d&scope=all") return jsonResponse(report);
    if (path === "/api/device_power?gran=hour") return jsonResponse(power);
    if (path === "/api/device_power?gran=day") return jsonResponse(power);
    if (path === "/api/device_power?gran=week") return jsonResponse(power);
    if (path === "/api/device_power?gran=month") return jsonResponse(power);
    return new Response(null, { status: 404 });
  });
}

function renderPanel(props: { active?: boolean; activeSeq?: number } = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <UsagePanel active={props.active ?? true} activeSeq={props.activeSeq ?? 0} />
    </QueryClientProvider>,
  );
}

describe("UsagePanel（P2 槽位6 用量页）", () => {
  it("两路落定渲染：meta 行 + 四 KPI（成功率/缓存份额 sub）+ KV 标签语义", async () => {
    vi.stubGlobal("fetch", okRouter());
    stubStore();
    renderPanel();
    expect(await screen.findByText(/近 24 小时 · 请求 5 行 · 报告 /)).toBeInTheDocument();
    expect(screen.getByText("KV 前缀缓存命中 token 份额 · 非响应缓存命中率")).toBeInTheDocument();
    // 请求数 5 + 成功率 80.0%
    expect(screen.getByText(/成功率 80\.0%/)).toBeInTheDocument();
    // Tokens 100 / out 50 · cached 25
    expect(screen.getByText(/\/ out 50 · cached 25/)).toBeInTheDocument();
    // 估算成本 ¥0.50（priced，无徽章）
    expect(screen.getByText("¥0.50")).toBeInTheDocument();
    // KV 份额 25.0% + sub 25 / 100 tokens
    expect(screen.getByText(/25\.0%/)).toBeInTheDocument();
    expect(screen.getByText(/25 \/ 100 tokens/)).toBeInTheDocument();
  });

  it("成本语义：unpriced → 未计价徽章（不冒认 ¥0）；partial → 下界徽章；cache_share null → 暂无数据", async () => {
    const r = structuredClone(REPORT_OK) as typeof REPORT_OK;
    r.totals = { ...r.totals, cost_estimate: null, cost_coverage: "unpriced", cache_share: null };
    vi.stubGlobal("fetch", okRouter(r));
    stubStore();
    renderPanel();
    // 「未计价」在 KPI 徽章 + 未计价客户端行多处出现（legacy 同款）→ 多匹配用 findAll
    expect((await screen.findAllByText("未计价")).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("暂无数据")).toBeInTheDocument();
    // 无 ¥ 断言限定成本 KPI 位（电费卡合法显示 ¥，legacy 同款不在此断言范围内）
    expect(document.querySelector('dd[data-kpi="cost"]')!.textContent).not.toMatch(/¥/);
  });

  it("partial 计价 → 部分未计价 · 下界徽章（金额旁标注）", async () => {
    const r = structuredClone(REPORT_OK) as typeof REPORT_OK;
    r.totals = { ...r.totals, cost_estimate: 0.5, cost_coverage: "partial" };
    vi.stubGlobal("fetch", okRouter(r));
    stubStore();
    renderPanel();
    expect(await screen.findByText("¥0.50")).toBeInTheDocument();
    expect(screen.getByText("部分未计价 · 下界")).toBeInTheDocument();
  });

  it("加载态：两路未落定 → KPI 「—」占位 + meta 正在读取 + 电费正在读取（不画假 0）", async () => {
    vi.stubGlobal("fetch", fetchRouter(() => new Promise<Response>(() => {})));
    stubStore();
    renderPanel();
    await waitFor(() => {
      const dds = document.querySelectorAll("dd[data-kpi]");
      expect(dds.length).toBe(4);
      expect([...dds].every((d) => d.textContent === "—")).toBe(true);
    });
    expect(screen.getAllByText(/正在读取/).length).toBeGreaterThanOrEqual(1); // meta 行 + 电费 note
  });

  it("report 失败 → 整页失效错误态（电费/云费同步失效）+ 重试；power 失败单独降级不拖垮整页", async () => {
    let reportFail = true;
    let powerFail = false;
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path.startsWith("/api/monitor-report")) {
        return reportFail ? jsonResponse({ error: "x" }, 500) : jsonResponse(REPORT_OK);
      }
      if (path.startsWith("/api/device_power")) {
        return powerFail ? jsonResponse({ error: "x" }, 500) : jsonResponse(POWER_OK);
      }
      return new Response(null, { status: 404 });
    }));
    stubStore();
    const user = userEvent.setup();
    renderPanel();
    expect(await screen.findByText("读取失败 — 用量报告暂不可取")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "重试" })).toBeInTheDocument();
    // KPI 全 —（不残留旧窗口数据）
    expect(document.querySelectorAll("dd[data-kpi]")[0]!.textContent).toBe("—");
    // I2：整页失效态下电费/云费同步失效（不保留上一窗口金额错挂窗口）
    expect(screen.getByText("取数失败 — 电费未更新（窗口数据已失效）")).toBeInTheDocument();
    expect(screen.getByText("取数失败 — 云费未更新")).toBeInTheDocument();
    // power 失败 + report 成功：整页正常，功耗单独降级为「暂不可用」（legacy
    // 同款——power 拉取失败与覆盖不足同形渲染，云费行不受影响）
    powerFail = true;
    reportFail = false;
    await user.click(screen.getByRole("button", { name: "重试" }));
    expect(await screen.findByText(/近 24 小时 · 请求 5 行/)).toBeInTheDocument();
    expect(screen.getByText("¥0.50")).toBeInTheDocument();
    expect(await screen.findByText("功耗数据暂不可用（覆盖不足）")).toBeInTheDocument();
    expect(screen.getByText(/云费（近 24 小时报告）：¥0\.50 · 电费见上（聚合区间与报告窗口可不同，不与云费求和）/)).toBeInTheDocument();
  });

  it("切窗：数据先清（I2 不挂旧数）→ 新窗口落定；同窗重复点击不重取", async () => {
    // 7d 报告挂起以便观察 I2 中间态（同步 stub 会让加载态一闪而过）
    let release7: ((r: Response) => void) | null = null;
    const gate7 = new Promise<Response>((res) => { release7 = res; });
    const fetchMock = fetchRouter((path) => {
      if (path === "/api/monitor-report?window=24h&scope=all") return jsonResponse(REPORT_OK);
      if (path === "/api/monitor-report?window=7d&scope=all") return gate7;
      if (path === "/api/device_power?gran=day") return jsonResponse(POWER_OK);
      if (path === "/api/device_power?gran=week") return jsonResponse(POWER_OK);
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);
    stubStore();
    const user = userEvent.setup();
    renderPanel();
    expect(await screen.findByText(/近 24 小时 · 请求 5 行/)).toBeInTheDocument();
    const calls24 = fetchMock.mock.calls.filter((c) => String(c[0]).includes("window=24h")).length;
    // 同窗重复点击 → 不重取（M1 去重语义：非 force 不重发）
    await user.click(screen.getByRole("button", { name: "24 小时" }));
    expect(fetchMock.mock.calls.filter((c) => String(c[0]).includes("window=24h")).length).toBe(calls24);
    // 切 7 天：先清数据（meta 正在读取，I2 不挂旧数）→ 放行后落定
    await user.click(screen.getByRole("button", { name: "7 天" }));
    expect(screen.getAllByText(/正在读取/).length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText(/近 24 小时 · 请求/)).toBeNull();
    release7!(jsonResponse(REPORT_OK));
    expect(await screen.findByText(/近 7 天 · 请求 5 行/)).toBeInTheDocument();
    expect(fetchMock.mock.calls.some((c) => String(c[0]) === "/api/device_power?gran=week")).toBe(true);
  });

  it("迟到响应按 seq 丢弃：切窗后旧窗口响应不写状态（金额不错挂窗口）", async () => {
    // 初始 24h 请求直接挂起（gate）；切 1h 落定后放行旧响应 → seq 守卫丢弃
    let release24: ((r: Response) => void) | null = null;
    const gate24 = new Promise<Response>((res) => { release24 = res; });
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/api/monitor-report?window=24h&scope=all") return gate24;
      if (path === "/api/monitor-report?window=1h&scope=all") {
        return jsonResponse({ ...REPORT_OK, window: "1h" });
      }
      if (path.startsWith("/api/device_power")) return jsonResponse(POWER_OK);
      return new Response(null, { status: 404 });
    }));
    stubStore();
    const user = userEvent.setup();
    renderPanel();
    // 初始 24h 在途 → 加载态（两路落定语义，不画旧数）
    expect(await screen.findByText(/近 24 小时 · 正在读取/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "1 小时" }));
    expect(await screen.findByText(/近 1 小时 · 请求 5 行/)).toBeInTheDocument();
    // 旧 24h 响应此刻迟到落定 → 不得覆盖 1h 数据（seq 守卫）
    release24!(jsonResponse(REPORT_OK));
    await act(async () => { await Promise.resolve(); });
    expect(screen.getByText(/近 1 小时 · 请求 5 行/)).toBeInTheDocument();
  });

  it("趋势：7d 4 桶/组合成日图（表 7 行）；unknown 不入图另作覆盖说明；分桶读数表", async () => {
    const series = Array.from({ length: 28 }, (_, i) => bucket(T + i * 21600, i % 3, 1, i % 2));
    const r = {
      ...REPORT_OK, series,
      coverage: { ...REPORT_OK.coverage, rows_scanned: 28 },   // meta 行数 = 扫描行数（legacy usage.js:190）
      totals: { ...REPORT_OK.totals, requests: 28 },
    };
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/api/monitor-report?window=24h&scope=all") return jsonResponse(REPORT_OK);
      if (path === "/api/monitor-report?window=7d&scope=all") return jsonResponse(r);
      if (path.startsWith("/api/device_power")) return jsonResponse(POWER_OK);
      return new Response(null, { status: 404 });
    }));
    stubStore();
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText(/近 24 小时/);
    await user.click(screen.getByRole("button", { name: "7 天" }));
    expect(await screen.findByText(/近 7 天 · 请求 28 行/)).toBeInTheDocument();
    // 分桶读数表：7 行（28 桶 ÷ 4）
    const rows = document.querySelectorAll("#af-use-trend-rows tr");
    expect(rows.length).toBe(7);
    // unknown 不入图：覆盖说明出现（每桶 unknown 请求 i%2，28 桶共 14）
    expect(await screen.findByText(/另有/)).toBeInTheDocument();
    expect(screen.getByText(/路由未知，未计入图/)).toBeInTheDocument();
    // 图内条形数 = 组数 7（SVG rect 本地+云各 1/组 → 14），unknown 无系列
    const bars = document.querySelectorAll("#af-use-trend-chart rect[data-series]");
    expect(bars.length).toBe(14);
  });

  it("空态：报告落定且 0 请求 → 「窗口内暂无请求」（加载中不假空）", async () => {
    const r = { ...REPORT_OK, totals: { ...REPORT_OK.totals, requests: 0 }, series: [bucket(T, 0, 0)] };
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path.startsWith("/api/monitor-report")) return jsonResponse(r);
      if (path.startsWith("/api/device_power")) return jsonResponse(POWER_OK);
      return new Response(null, { status: 404 });
    }));
    stubStore();
    renderPanel();
    expect(await screen.findByText("窗口内暂无请求")).toBeInTheDocument();
  });

  it("模型表：location=unknown 不进表（2026-11-29 裁决）；列值与未计价/（下界）语义", async () => {
    vi.stubGlobal("fetch", okRouter());
    stubStore();
    renderPanel();
    await screen.findByText(/近 24 小时 · 请求 5 行/);
    expect(screen.getByText("m-local")).toBeInTheDocument();
    expect(screen.getByText("m-cloud")).toBeInTheDocument();
    expect(screen.getByText(/云端 · deepseek/)).toBeInTheDocument();
    expect(screen.queryByText(/未知路由/)).toBeNull(); // unknown 过滤
    // 份额 = tokens_in/totalIn：60% / 40%
    expect(screen.getByText("60.0%")).toBeInTheDocument();
    expect(screen.getByText("40.0%")).toBeInTheDocument();
    // partial → （下界）
    expect(screen.getByText(/（下界）/)).toBeInTheDocument();
  });

  it("客户端表：unknown 待认领 + 识别按钮（data-claim 委托 monitor.js）；unidentified 历史 无按钮", async () => {
    vi.stubGlobal("fetch", okRouter());
    stubStore();
    renderPanel();
    await screen.findByText(/近 24 小时 · 请求 5 行/);
    expect(screen.getByText("claude-code")).toBeInTheDocument();
    expect(screen.getByText("待认领")).toBeInTheDocument();
    expect(screen.getByText("历史")).toBeInTheDocument();
    const claim = screen.getByRole("button", { name: "识别" });
    expect(claim.getAttribute("data-claim")).toBe("unknown");
  });

  it("iff-agents-changed → 强制重取（绕过 M1 去重，认领后报告换新）", async () => {
    const fetchMock = okRouter();
    vi.stubGlobal("fetch", fetchMock);
    stubStore();
    renderPanel();
    await screen.findByText(/近 24 小时 · 请求 5 行/);
    const before = fetchMock.mock.calls.filter((c) => String(c[0]).startsWith("/api/monitor-report")).length;
    await act(async () => {
      window.dispatchEvent(new Event("iff-agents-changed"));
    });
    await waitFor(() => {
      const after = fetchMock.mock.calls.filter((c) => String(c[0]).startsWith("/api/monitor-report")).length;
      expect(after).toBeGreaterThan(before);
    });
  });

  it("电费卡：合计 + 来源/覆盖披露 + 缺测桶；云费单列不求和", async () => {
    vi.stubGlobal("fetch", okRouter());
    stubStore();
    renderPanel();
    expect(await screen.findByText("¥2.50")).toBeInTheDocument();
    expect(screen.getByText(/2\.5 度 · 平均 90W/)).toBeInTheDocument();
    expect(screen.getByText("¥1/度")).toBeInTheDocument();
    expect(screen.getByText(/来源：\/api\/device_power · GPU 板卡功耗估算（非整机电费）· 按天聚合 · 覆盖近 30 天（≠ 所选近 24 小时窗口）/)).toBeInTheDocument();
    expect(screen.getByText(/缺测 1 桶/)).toBeInTheDocument();
    // 云费行（报告窗口）与电费（聚合区间）单列
    expect(screen.getByText(/云费（近 24 小时报告）：¥0\.50 · 电费见上（聚合区间与报告窗口可不同，不与云费求和）/)).toBeInTheDocument();
  });

  it("功耗不可用：available=false → 「暂不可用」说明（不把缺测当免费）", async () => {
    const p = { ...POWER_OK, available: false, totals: { ...POWER_OK.totals, yuan: 0, avg_w: null } };
    vi.stubGlobal("fetch", okRouter(REPORT_OK, p));
    stubStore();
    renderPanel();
    expect(await screen.findByText("功耗数据暂不可用（覆盖不足）")).toBeInTheDocument();
    expect(screen.getByText(/采样每 60s 进行，覆盖不足时不计入合计，不把缺测当免费/)).toBeInTheDocument();
  });

  it("截断横幅：coverage.truncated → 如实标注", async () => {
    const r = { ...REPORT_OK, coverage: { ...REPORT_OK.coverage, truncated: true } };
    vi.stubGlobal("fetch", okRouter(r));
    stubStore();
    renderPanel();
    expect(await screen.findByText(/报告不完整：达到扫描安全上限，统计可能少于实际（如实标注，不冒认完整）/)).toBeInTheDocument();
  });
});
