/* S7-① 网关总览工作台（O5 设计 §3.1）：硬件遥测条（darwin/linux 双形态 +
 * 降级）+ 一键接入卡（三目标/池选择//pool 前缀/剪贴板）+ 近 1h 流量 +
 * 近 7 天调用趋势 + 今日活跃模型分布（受限降级引导）。 */
import { within, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { setTelemetryKey } from "./telemetryKey";
import { StatusWorkbench } from "./StatusWorkbench";

afterEach(() => {
  vi.unstubAllGlobals();
  setTelemetryKey(null);
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const DARWIN_HOST = {
  source: "sysctl+vm_stat", state: "ok",
  chip: "Apple M4 Max（合成示例）",
  mem_total_bytes: 68 * 1024 ** 3,
  mem_used_bytes: 24 * 1024 ** 3,
  inference_budget_bytes: 60 * 1024 ** 3,
};

const LINUX_HOST = {
  source: "nvidia-smi", state: "ok",
  gpus: [{ name: "Synthetic GPU 90（合成示例）", used_mb: 6000, total_mb: 24564, util_pct: 37 }],
  external_hint: true,
};

const GPU_VIEW = {
  mode: "exclusive" as const, exclusive: ["e1"], shared: [],
  source: "nvidia-smi", vram_used_mb: 6000, vram_total_mb: 24564, util_pct: 37,
};

const EMPTY_POOLS = { instance: "i", config_version: "c", revision: 0, pools: {} };

const METRICS = (window: string, requests: number) => ({
  window, from_ts: null, to_ts: "2026-12-12T00:00:00Z",
  totals: { requests, errors: 1, error_rate: 0.1, tokens_in: 100, tokens_in_cached: 25, tokens_out: 50,
            p50_ms: 120, p95_ms: 300, ttft_p50_ms: 90, ttft_samples: requests },   // Q08 T1a 增键
  by_status: { "2xx": requests - 1, "5xx": 1 },
});

const METRICS_WITH_MODEL = {
  ...METRICS("day", 9),
  by_model: [
    { model: "m1", requests: 6, errors: 0, tokens_in: 60, tokens_in_cached: 10, tokens_out: 30,
      duration_sum_ms: 600, duration_p50_ms: 100, duration_p95_ms: 200, ttft_p50_ms: 80, ttft_p95_ms: 160 },
    { model: "m2", requests: 3, errors: 1, tokens_in: 40, tokens_in_cached: 15, tokens_out: 20,
      duration_sum_ms: 300, duration_p50_ms: 100, duration_p95_ms: 180, ttft_p50_ms: 60, ttft_p95_ms: 120 },
  ],
};

/** 按宿主形态 stub 全部端点。 */
function stubGateway(opts: { host: unknown; pools?: unknown; metricsDay?: unknown; runtime?: unknown;
                            catalog?: unknown; daily?: unknown; metrics1h?: unknown; metricsFail?: boolean;
                            status?: unknown; anomalies?: unknown[] }) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
    const path = url.pathname;
    if (path === "/api/gpu") return jsonResponse({ ...GPU_VIEW, host: opts.host });
    if (path === "/api/status") return jsonResponse({ name: "af", version: "0.1.2", started_at: "", upstreams: 0, requests_total: 0 });
    if (path === "/admin/pools") return jsonResponse(opts.pools ?? EMPTY_POOLS);
    if (path === "/admin/pools/catalog") return jsonResponse(opts.catalog ?? { local: [], cloud: [] });
    if (path === "/admin/pools/status") return jsonResponse(opts.status ?? { pools: {} });
    if (path === "/api/anomalies") return jsonResponse({ events: opts.anomalies ?? [], count: (opts.anomalies ?? []).length });
    if (path === "/api/metrics/daily") {
      return jsonResponse(opts.daily ?? { days: Array.from({ length: 7 }, (_v, i) => {
        const d = new Date(Date.now() - (6 - i) * 86400000).toISOString().slice(0, 10);
        return { date: d, requests: i === 3 ? 0 : 5 + i, errors: 0, tokens_in: 10, tokens_in_cached: 2, tokens_out: 4 };
      }) });
    }
    if (path === "/api/engines") return jsonResponse(opts.runtime ?? { engines: {}, switch_target: null });
    if (path === "/api/metrics" && url.searchParams.get("window") === "1h") {
      if (opts.metricsFail) return jsonResponse({ error: "boom" }, 500);
      return jsonResponse(opts.metrics1h ?? METRICS("1h", 5));
    }
    if (path === "/api/metrics" && url.searchParams.get("window") === "24h") return jsonResponse(METRICS("24h", 40));
    if (path === "/api/metrics" && url.searchParams.get("window") === "7d") return jsonResponse(METRICS("7d", 300));
    if (path === "/api/metrics" && url.searchParams.get("window") === "day") {
      return jsonResponse(opts.metricsDay ?? METRICS("day", 9));
    }
    return jsonResponse({}, 404);
  }));
}

function renderBench() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><StatusWorkbench /></QueryClientProvider>);
}

describe("S7-① 硬件遥测条（darwin-arm64 统一内存形态）", () => {
  it("芯片铭牌 + 统一内存分段 + 推理预算 + 跳转本地推理", async () => {
    stubGateway({ host: DARWIN_HOST });
    renderBench();
    const strip = await screen.findByTestId("hw-strip");
    await waitFor(() => {
      expect(strip.textContent).toContain("Apple M4 Max（合成示例）");
      expect(strip.textContent).toContain("统一内存");
      expect(strip.textContent).toContain("68 GB");   // 总量
      expect(strip.textContent).toContain("60 GB");   // 推理预算
    });
    const link = screen.getByTestId("hw-local-link");
    expect(link.getAttribute("href")).toBe("#/local");
  });
});

describe("S7-① 硬件遥测条（linux-x64 CUDA 形态）", () => {
  it("GPU 型号 + VRAM 条 + 利用率 + external_hint 告警与一键释放", async () => {
    stubGateway({
      host: LINUX_HOST,
      runtime: { engines: { e1: { type: "generic", models: ["m1"], port: 1, gpu_role: "exclusive", ownership: "owned", pid: 42, health: "healthy", error: false, sleep_supported: false, sleeping: false } }, switch_target: null },
    });
    renderBench();
    const strip = await screen.findByTestId("hw-strip");
    await waitFor(() => {
      expect(strip.textContent).toContain("Synthetic GPU 90（合成示例）");
      expect(strip.textContent).toContain("37%");     // 利用率
    });
    expect(screen.getByTestId("gpu-external-hint")).toBeInTheDocument();
    const user = userEvent.setup();
    const stops: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      if (url.pathname === "/admin/engines/e1/stop" && init?.method === "POST") {
        stops.push(url.pathname);
        return jsonResponse({ status: "stopped" });
      }
      if (url.pathname === "/api/engines") {
        return jsonResponse({ engines: { e1: { type: "generic", models: ["m1"], port: 1, gpu_role: "exclusive", ownership: "owned", pid: 42, health: "healthy", error: false, sleep_supported: false, sleeping: false } }, switch_target: null });
      }
      if (url.pathname === "/api/gpu") return jsonResponse({ ...GPU_VIEW, host: LINUX_HOST });
      if (url.pathname === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
      if (path_admin_pools(url)) return jsonResponse(EMPTY_POOLS);
      return jsonResponse(METRICS("1h", 5));
    }));
    await user.click(screen.getByTestId("gpu-release-af"));
    await waitFor(() => expect(stops).toEqual(["/admin/engines/e1/stop"]));
  });

  it("host 降级 unknown → 如实降级文案（不伪造数值）", async () => {
    stubGateway({ host: { source: "host", state: "unknown" } });
    renderBench();
    const strip = await screen.findByTestId("hw-strip");
    expect(strip.textContent).toContain("宿主画像不可用");
  });
});

function path_admin_pools(url: URL): boolean {
  return url.pathname === "/admin/pools";
}

describe("S7-① 一键接入卡", () => {
  it("默认 Claude Code 片段 + 池选择 + /pool/<name>/v1 前缀切换 + 剪贴板复制", async () => {
    const user = userEvent.setup();
    const writes: string[] = [];
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: async (t: string) => { writes.push(t); } },
    });
    stubGateway({
      host: DARWIN_HOST,
      pools: {
        instance: "i", config_version: "c", revision: 1,
        pools: { "fabric-a": { enabled: true, strategy: "priority_failover", allowed_locations: ["local"], allow_cross_location: true, max_attempts: 3, candidates: [{ id: "c1", priority: 1, kind: "local", model_name: "lm-1" }] } },
      },
    });
    renderBench();
    const snippet = await screen.findByTestId("connect-snippet");
    // 统一 /v1 面（默认无池）
    expect(snippet.textContent).toContain(`export ANTHROPIC_BASE_URL='${window.location.origin}'`);
    // 切目标池 + 勾选池前缀 → /pool/fabric-a 根（claude 自拼 /v1/messages）
    await waitFor(() =>
      expect(screen.getByTestId("connect-pool-select").textContent).toContain("fabric-a"));
    await user.selectOptions(screen.getByTestId("connect-pool-select"), "fabric-a");
    await user.click(screen.getByTestId("connect-pool-prefix"));
    expect(snippet.textContent).toContain("/pool/a");  // S7g-2：池段剥一层 fabric-
    expect(snippet.textContent).toContain("export ANTHROPIC_MODEL='lm-1'");
    // Codex 目标：池前缀形态为 /pool/a/v1（S7g-2 池段剥一层）
    await user.click(screen.getByTestId("connect-target-codex"));
    expect(screen.getByTestId("connect-snippet").textContent).toContain("/pool/a/v1");
    // 复制（真实剪贴板调用）
    await user.click(screen.getByTestId("connect-copy"));
    await waitFor(() => expect(writes.length).toBe(1));
    expect(writes[0]).toContain("/pool/a/v1");
  });

  it("F07 回落：writeText 拒绝 → execCommand 回退仍报「已复制」（真写入不假报）", async () => {
    const user = userEvent.setup();
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: async () => { throw new DOMException("denied", "NotAllowedError"); } },
    });
    const exec = vi.fn(() => true);
    (document as unknown as { execCommand: unknown }).execCommand = exec;
    stubGateway({ host: DARWIN_HOST });
    renderBench();
    await screen.findByTestId("connect-snippet");
    await user.click(screen.getByTestId("connect-copy"));
    await waitFor(() => expect(exec).toHaveBeenCalledWith("copy"));
    expect(await screen.findByTestId("connect-copy")).toHaveTextContent("已复制");
    expect(screen.queryByTestId("connect-copy-manual")).toBeNull();
    delete (document as unknown as { execCommand?: unknown }).execCommand;
  });

  it("F07 手动回落：clipboard 缺失 + execCommand 不可用 → 只读选中框展开，绝不假报已复制", async () => {
    const user = userEvent.setup();
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: undefined });
    delete (document as unknown as { execCommand?: unknown }).execCommand;
    stubGateway({ host: DARWIN_HOST });
    renderBench();
    const snippet = await screen.findByTestId("connect-snippet");
    await user.click(screen.getByTestId("connect-copy"));
    const box = await screen.findByTestId("connect-copy-manual-text") as HTMLTextAreaElement;
    expect(box.value).toBe(snippet.textContent);
    expect(screen.getByTestId("connect-copy")).toHaveTextContent("重试复制");
    expect(screen.getByTestId("connect-copy")).not.toHaveTextContent("已复制");
    delete (document as unknown as { execCommand?: unknown }).execCommand;
  });

  it("凭据占位脱敏：片段只含 <your-gateway-key> 占位（真实 key 永不出场）", async () => {
    stubGateway({ host: DARWIN_HOST });
    renderBench();
    const snippet = await screen.findByTestId("connect-snippet");
    expect(snippet.textContent).toContain("<your-gateway-key>");
  });
});

describe("S7-① 流量与趋势", () => {
  it("近 1h 流量卡：请求/成功率/缓存命中率 + 近 7 天四窗柱状趋势", async () => {
    stubGateway({ host: DARWIN_HOST });
    renderBench();
    const one = await screen.findByTestId("traffic-1h");
    await waitFor(() => {
      expect(one.textContent).toContain("5");        // 近 1h 请求
      expect(one.textContent).toContain("TTFT p50");
      // Q08 T2：TTFT= totals 全局分位直算（无凭据门；by_model 加权废止）——
      // METRICS fixture ttft_p50_ms=90 × ttft_samples=5
      expect(one.textContent).toContain("90ms（5 样本）");
    });
    const trend = screen.getByTestId("trend-strip");
    expect(trend.textContent).toContain("300");      // 7d 总量
    expect(trend.textContent).toContain("9");        // 今日
  });

  it("今日活跃模型分布：day 窗 by_model 渲染", async () => {
    stubGateway({ host: DARWIN_HOST, metricsDay: METRICS_WITH_MODEL });
    renderBench();
    const dist = await screen.findByTestId("today-models");
    await waitFor(() => {
      expect(dist.textContent).toContain("m1");
      expect(dist.textContent).toContain("m2");
    });
  });

  it("by_model 受限降级（无钥匙）→ 接钥匙引导（不渲染空表）", async () => {
    stubGateway({
      host: DARWIN_HOST,
      metricsDay: { ...METRICS("day", 9), restricted_sections: ["by_pool", "by_model"] },
    });
    renderBench();
    const dist = await screen.findByTestId("today-models");
    expect(dist.textContent).toContain("接入钥匙后可见");
  });

  it("会话钥匙在场 → metrics 请求携带 Bearer（by_model 恢复渲染）", async () => {
    let auth: string | null = null;
    stubGateway({ host: DARWIN_HOST, metricsDay: METRICS_WITH_MODEL });
    const realFetch = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      if (url.pathname === "/api/metrics") auth = new Headers(init?.headers).get("Authorization");
      return (realFetch as unknown as (i: RequestInfo | URL, i2?: RequestInit) => Promise<Response>)(input, init);
    }));
    setTelemetryKey("sk-af-session");
    renderBench();
    await waitFor(() => expect(auth).toBe("Bearer sk-af-session"));
    await waitFor(() =>
      expect(screen.getByTestId("today-models").textContent).toContain("m1"));
  });
});


/* ── Q05 首次接入引导卡（0.1.42 T1b） ── */
describe("Q05 首次接入引导卡", () => {
  it("空目录+空池 → 引导卡三入口；跳过落 localStorage 不再出现", async () => {
    const user = userEvent.setup();
    stubGateway({ host: DARWIN_HOST });
    renderBench();
    await screen.findByTestId("onboarding-card");
    expect(screen.getByTestId("onboard-go-cloud")).toHaveAttribute("href", "#/cloud");
    expect(screen.getByTestId("onboard-go-local")).toHaveAttribute("href", "#/local");
    expect(screen.getByTestId("onboard-go-import")).toHaveAttribute("href", "#/settings?import=1");
    await user.click(screen.getByTestId("onboard-skip"));
    await waitFor(() => expect(screen.queryByTestId("onboarding-card")).toBeNull());
    expect(localStorage.getItem("af-onboarding-dismissed")).toBe("1");
  });

  it("目录有已配置模型 → 不出现引导卡（F08 归池页承接）", async () => {
    stubGateway({ host: DARWIN_HOST,
      catalog: { local: [{ id: "e1", models: ["lm-1"] }], cloud: [] } });
    renderBench();
    await screen.findByTestId("workbench-status");
    await waitFor(() => expect(screen.queryByTestId("onboarding-card")).toBeNull());
  });
});


/* ── Q08 T2：四态区分 + TTFT 直消费 + 双趋势分离（0.1.43） ── */
describe("Q08 指标四态与 TTFT 直消费", () => {
  it("正常有数：TTFT= totals 直算值（by_model 加权废止）；phase=正常有数", async () => {
    stubGateway({ host: DARWIN_HOST,
      metrics1h: { ...METRICS("1h", 5),
        totals: { requests: 100, errors: 1, error_rate: 0.01, tokens_in: 100,
                  tokens_in_cached: 25, tokens_out: 50, p50_ms: 120, p95_ms: 300,
                  ttft_p50_ms: 137, ttft_samples: 42 },
        by_model: [{ model: "m-x", requests: 100, errors: 0, tokens_in: 1,
                     tokens_in_cached: 0, tokens_out: 1, duration_sum_ms: 1,
                     duration_p50_ms: 999, duration_p95_ms: 999,
                     ttft_p50_ms: 999, ttft_p95_ms: 999 }] } });
    renderBench();
    expect(await screen.findByTestId("ttft-p50")).toHaveTextContent("137ms（42 样本）");
    expect(screen.getByTestId("ttft-p50").textContent).not.toContain("加权");
    expect(screen.getByTestId("metrics-phase")).toHaveTextContent("正常有数");
  });

  it("空数据：requests=0 → TTFT「—」绝不显示「需钥匙」；phase=空数据", async () => {
    stubGateway({ host: DARWIN_HOST,
      metrics1h: { ...METRICS("1h", 0),
        totals: { requests: 0, errors: 0, error_rate: 0, tokens_in: 0,
                  tokens_in_cached: 0, tokens_out: 0, p50_ms: 0, p95_ms: 0,
                  ttft_p50_ms: null, ttft_samples: 0 } } });
    renderBench();
    expect(await screen.findByTestId("ttft-p50")).toHaveTextContent("—");
    expect(screen.getByTestId("metrics-phase")).toHaveTextContent("空数据");
  });

  it("请求失败：metrics 500 → phase=请求失败", async () => {
    stubGateway({ host: DARWIN_HOST, metricsFail: true });
    renderBench();
    // error 态 traffic-1h 不渲染（{one ? …} 守卫）——直接等 phase 稳态
    await waitFor(() => expect(screen.getByTestId("metrics-phase")).toHaveTextContent("请求失败"));
  });

  it("权限不足：restricted_sections 显式 → phase=权限不足（TTFT totals 仍可见）", async () => {
    stubGateway({ host: DARWIN_HOST,
      metrics1h: { ...METRICS("1h", 5), restricted_sections: ["by_model", "by_pool"] } });
    renderBench();
    await screen.findByTestId("traffic-1h");
    await waitFor(() => expect(screen.getByTestId("metrics-phase")).toHaveTextContent("权限不足"));
    expect(screen.getByTestId("ttft-p50").textContent).toContain("ms");
  });
});

describe("Q08 双趋势分离", () => {
  it("近 7 日逐日趋势（daily 端点 7 桶含空日）与多窗口累计并存在位", async () => {
    stubGateway({ host: DARWIN_HOST });
    renderBench();
    const daily = await screen.findByTestId("trend-daily");
    expect(within(daily).getAllByTestId(/^trend-daily-\d{4}-\d{2}-\d{2}$/)).toHaveLength(7);
    // 空日（i===3）也在场（空日补 0 断言——值为 0 的柱）
    const zeroCol = within(daily).getAllByTestId(/^trend-daily-\d{4}-\d{2}-\d{2}$/)
      .find((el) => el.textContent?.includes("0"));
    expect(zeroCol).toBeDefined();
  });
});

// W2 补件①（整体层 pins）：下钻本体——白名单映射键、无死链、裸链收编。
describe("W2 补件 下钻入口", () => {
  const STATUS_WITH_HEALTH = {
    pools: { "fabric-a": { openai: { error: null, chosen: { id: "c2" }, decisions: [] },
      health: { observed_at: 1766620800000, candidates: { c2: { state: "cooling" } }, summary: { openai: { available: 0, total: 2 } } } } },
  };
  const ANOMALIES = [
    { id: "e1", ts: "2026-12-25T00:00:00Z", category: "model", severity: "error",
      model: "lm-1", message: "engine health failing", status_code: null,
      possible_cause: "引擎进程失联", detail: null },
    { id: "e2", ts: "2026-12-25T00:01:00Z", category: "auth", severity: "warning",
      model: null, message: "upstream 401", status_code: 401,
      possible_cause: "凭据失效", detail: null },
  ];

  it("健康卡链携带 health=cooling（裸链 #/pools 收编）", async () => {
    stubGateway({ host: LINUX_HOST, pools: STATUS_WITH_HEALTH.pools,
      status: STATUS_WITH_HEALTH });
    renderBench();
    const go = await screen.findByTestId("status-health-go-fabric-a");
    expect(go.getAttribute("href")).toBe("#/pools?health=cooling");
  });

  it("model/routing 异常 → usage?outcome=failed；auth 显式无下钻", async () => {
    stubGateway({ host: LINUX_HOST, anomalies: ANOMALIES });
    renderBench();
    const goUsage = await screen.findByTestId("status-anomaly-go-usage-e1");
    expect(goUsage.getAttribute("href")).toBe("#/usage?outcome=failed");
    expect(screen.queryByTestId("status-anomaly-go-usage-e2")).toBeNull();
    expect(screen.getByText("（auth 域无下钻）")).toBeInTheDocument();
  });
});
