import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StatusPage } from "./StatusPage";

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <StatusPage />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

/** 按 path 前缀路由的 fetch 桩：状态页同时拉 /api/status、/api/engines、/api/gpu。 */
function stubRoutes(routes: Record<string, () => Response>) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input
      : input instanceof URL ? input.toString() : input.url;
    const path = url.replace(/^https?:\/\/[^/]+/, "");
    const hit = Object.keys(routes).find((p) => path === p || path.startsWith(`${p}?`)
      || (p.endsWith("/") && path.startsWith(p)));
    if (!hit) throw new Error(`unexpected fetch: ${path}`);
    return routes[hit]();
  }));
}

function baseRoutes(over: Record<string, () => Response> = {}) {
  return {
    "/api/status": () => jsonResponse({ name: "atlasfabric", version: "0.1.3", started_at: "", root: "/x", upstreams: 0, requests_total: 0 }),
    "/api/engines": () => jsonResponse({ engines: {}, switch_target: null }),
    "/api/gpu": () => jsonResponse({ mode: "idle", exclusive: [], shared: [], source: "unavailable", vram_used_mb: null, vram_total_mb: null, util_pct: null }),
    "/api/anomalies": () => jsonResponse({ events: [], count: 0 }),
    "/api/metrics": () => jsonResponse({
      window: "1h", from_ts: "2026-12-05T10:00:00Z", to_ts: "2026-12-05T11:00:00Z",
      totals: { requests: 0, errors: 0, error_rate: 0, tokens_in: 0, tokens_in_cached: 0, tokens_out: 0 },
      by_model: [], by_status: { "2xx": 0, "4xx": 0, "5xx": 0 },
    }),
    ...over,
  };
}

function runtimeEntry(over: Record<string, unknown> = {}) {
  return { type: "vllm", models: ["m1"], port: 8007, gpu_role: "exclusive",
           ownership: "stopped", pid: null, health: null, error: false,
           sleep_supported: false, sleeping: false, ...over };
}

describe("StatusPage 网关状态块", () => {
  it("网关状态块渲染（版本/数据根/上游数/累计请求）", async () => {
    stubRoutes(baseRoutes({
      "/api/status": () => jsonResponse({ name: "atlasfabric", version: "0.1.3", started_at: "2026-12-04T08:00:00Z", root: "/home/x/.atlasfabric", upstreams: 12, requests_total: 42 }),
    }));
    renderPage();
    expect(await screen.findByTestId("status-version")).toHaveTextContent("0.1.3");
    expect(screen.getByTestId("status-root")).toHaveTextContent("/home/x/.atlasfabric");
    expect(screen.getByTestId("status-upstreams")).toHaveTextContent("12");
    expect(screen.getByTestId("status-requests")).toHaveTextContent("42");
  });

  it("网关不可达 → 错误态文案，不冒充数据", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({}, 500)));
    renderPage();
    expect(await screen.findByTestId("status-error")).toBeInTheDocument();
  });
});

describe("StatusPage 引擎生命周期块（③-2 实装）", () => {
  it("uc-* 占位全退场：③-2 三块 + ③-3 两块实卡化", async () => {
    stubRoutes(baseRoutes());
    renderPage();
    await screen.findByTestId("engine-block");
    for (const id of ["uc-engine", "uc-gpu", "uc-ops", "uc-anomaly", "uc-metrics"]) {
      expect(screen.queryByTestId(id)).not.toBeInTheDocument();
    }
    expect(screen.getByTestId("anomaly-block")).toBeInTheDocument();
    expect(screen.getByTestId("metrics-block")).toBeInTheDocument();
  });

  it("引擎行渲染运行态（模型/端口/归属/健康）", async () => {
    stubRoutes(baseRoutes({
      "/api/engines": () => jsonResponse({
        engines: { e1: runtimeEntry({ ownership: "owned", pid: 42, health: "healthy" }) },
        switch_target: null,
      }),
    }));
    renderPage();
    const row = await screen.findByTestId("engine-row-e1");
    expect(row).toHaveTextContent("m1");
    expect(row).toHaveTextContent("8007");
    expect(row).toHaveTextContent("自有");
    expect(row).toHaveTextContent("healthy");
  });

  it("按钮状态机：stopped→启动；owned healthy→停止+睡眠（支持时）；sleeping→唤醒", async () => {
    stubRoutes(baseRoutes({
      "/api/engines": () => jsonResponse({
        engines: {
          est: runtimeEntry({}),
          eow: runtimeEntry({ ownership: "owned", pid: 7, health: "healthy", sleep_supported: true }),
          esl: runtimeEntry({ ownership: "owned", pid: 8, health: "healthy", sleep_supported: true, sleeping: true }),
        },
        switch_target: null,
      }),
    }));
    renderPage();
    await screen.findByTestId("engine-row-est");
    expect(screen.getByTestId("engine-start-est")).toBeInTheDocument();
    expect(screen.queryByTestId("engine-stop-est")).not.toBeInTheDocument();
    expect(screen.getByTestId("engine-stop-eow")).toBeInTheDocument();
    expect(screen.getByTestId("engine-sleep-eow")).toBeInTheDocument();
    expect(screen.getByTestId("engine-wake-esl")).toBeInTheDocument();
    expect(screen.queryByTestId("engine-start-eow")).not.toBeInTheDocument();
  });

  it("外部持有引擎：只读徽标 + 无操作按钮（零信号红线）", async () => {
    stubRoutes(baseRoutes({
      "/api/engines": () => jsonResponse({
        engines: { efo: runtimeEntry({ ownership: "foreign", pid: 9, health: null }) },
        switch_target: null,
      }),
    }));
    renderPage();
    await screen.findByTestId("engine-row-efo");
    expect(screen.getByTestId("engine-readonly-efo")).toBeInTheDocument();
    for (const act of ["start", "stop", "sleep", "wake"]) {
      expect(screen.queryByTestId(`engine-${act}-efo`)).not.toBeInTheDocument();
    }
  });

  it("停止需确认：取消不请求；确认发 POST /admin/engines/eow/stop", async () => {
    const user = userEvent.setup();
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    const postPaths: string[] = [];
    stubRoutes(baseRoutes({
      "/api/engines": () => jsonResponse({
        engines: { eow: runtimeEntry({ ownership: "owned", pid: 7, health: "healthy" }) },
        switch_target: null,
      }),
      "/admin/engines/": () => { postPaths.push("hit"); return jsonResponse({ status: "stopped" }); },
    }));
    renderPage();
    await user.click(await screen.findByTestId("engine-stop-eow"));
    expect(confirm).toHaveBeenCalled();
    await waitFor(() => expect(postPaths).toHaveLength(0)); // 取消 → 零请求
    confirm.mockReturnValue(true);
    await user.click(screen.getByTestId("engine-stop-eow"));
    await waitFor(() => expect(postPaths).toHaveLength(1));
    const calls = (fetch as ReturnType<typeof vi.fn>).mock.calls as unknown as Array<[RequestInfo]>;
    expect(calls.some((c) => String(c[0]).includes("/admin/engines/eow/stop"))).toBe(true);
  });

  it("引擎视图拉取失败 → 错误态，不冒充数据", async () => {
    stubRoutes(baseRoutes({
      "/api/engines": () => jsonResponse({}, 500),
    }));
    renderPage();
    expect(await screen.findByTestId("engine-block-error")).toBeInTheDocument();
  });

  it("切换进行中（switch_target 非空）→ 显式提示", async () => {
    stubRoutes(baseRoutes({
      "/api/engines": () => jsonResponse({ engines: {}, switch_target: "e2" }),
    }));
    renderPage();
    expect(await screen.findByTestId("engine-switching")).toBeInTheDocument();
  });
});

describe("StatusPage GPU 块（③-2 实装）", () => {
  it("mode + VRAM 数值渲染", async () => {
    stubRoutes(baseRoutes({
      "/api/gpu": () => jsonResponse({ mode: "exclusive", exclusive: ["e1"], shared: [], source: "nvidia-smi", vram_used_mb: 20480, vram_total_mb: 32768, util_pct: 91 }),
    }));
    renderPage();
    expect(await screen.findByTestId("gpu-mode")).toHaveTextContent("独占");
    expect(screen.getByTestId("gpu-vram")).toHaveTextContent("20480");
    expect(screen.getByTestId("gpu-vram")).toHaveTextContent("32768");
    expect(screen.getByTestId("gpu-vram")).toHaveTextContent("91%");
  });

  it("VRAM 不可用 → 「不可用」，绝不显示 0", async () => {
    stubRoutes(baseRoutes({
      "/api/gpu": () => jsonResponse({ mode: "idle", exclusive: [], shared: [], source: "unavailable", vram_used_mb: null, vram_total_mb: null, util_pct: null }),
    }));
    renderPage();
    const vram = await screen.findByTestId("gpu-vram");
    expect(vram).toHaveTextContent("不可用");
    expect(vram.textContent).not.toMatch(/\b0\b/);
  });

  it("idle + 高显存 → external_hint 提示外部占用", async () => {
    stubRoutes(baseRoutes({
      "/api/gpu": () => jsonResponse({ mode: "idle", exclusive: [], shared: [], source: "nvidia-smi", vram_used_mb: 20480, vram_total_mb: 32768, util_pct: 0, external_hint: true }),
    }));
    renderPage();
    expect(await screen.findByTestId("gpu-external-hint")).toBeInTheDocument();
  });

  it("GPU 拉取失败 → 错误态", async () => {
    stubRoutes(baseRoutes({ "/api/gpu": () => jsonResponse({}, 500) }));
    renderPage();
    expect(await screen.findByTestId("gpu-block-error")).toBeInTheDocument();
  });
});

describe("StatusPage 运维块（③-2 实装）", () => {
  it("一致性校验 → POST /admin/ops/reconcile 并呈现动作结果", async () => {
    const user = userEvent.setup();
    stubRoutes(baseRoutes({
      "/admin/ops/reconcile": () => jsonResponse({ actions: ["confirmed: e1 (pid 42)"] }),
    }));
    renderPage();
    await user.click(await screen.findByTestId("ops-reconcile"));
    expect(await screen.findByTestId("ops-reconcile-result")).toHaveTextContent("confirmed: e1 (pid 42)");
  });

  it("重置为危险操作：确认文案含「不含 CUDA 清理」；取消不发请求", async () => {
    const user = userEvent.setup();
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    let resetCalled = 0;
    stubRoutes(baseRoutes({
      "/admin/ops/reset": () => { resetCalled += 1; return jsonResponse({ status: "reset", stopped: [] }); },
    }));
    renderPage();
    await user.click(await screen.findByTestId("ops-reset"));
    expect(confirm).toHaveBeenCalled();
    expect(String(confirm.mock.calls[0][0])).toContain("不含 CUDA 清理");
    expect(resetCalled).toBe(0);
    confirm.mockReturnValue(true);
    await user.click(screen.getByTestId("ops-reset"));
    await waitFor(() => expect(resetCalled).toBe(1));
  });

  it("重置语义说明常驻可见（降级运维，R8）", async () => {
    stubRoutes(baseRoutes());
    renderPage();
    expect(await screen.findByTestId("ops-note")).toHaveTextContent("不含 CUDA 清理");
  });
});

describe("StatusPage 异常/指标块（③-3 实装）", () => {
  it("异常表渲染 severity 徽标 + 可能原因；空缓冲显示「暂无异常事件」", async () => {
    stubRoutes(baseRoutes({
      "/api/anomalies": () => jsonResponse({
        events: [{
          id: "a1", ts: "2026-12-05T10:00:00Z", category: "auth", severity: "warning",
          model: "demo", message: "invalid_api_key 拒绝", status_code: 401,
          possible_cause: "密钥缺失或不在授权清单", detail: null,
        }],
        count: 1,
      }),
    }));
    renderPage();
    const row = await screen.findByTestId("anomaly-row-a1");
    expect(row).toHaveTextContent("警告");
    expect(row).toHaveTextContent("鉴权");
    expect(row).toHaveTextContent("invalid_api_key 拒绝");
    expect(row).toHaveTextContent("密钥缺失或不在授权清单");
    expect(row).toHaveTextContent("HTTP 401");
  });

  it("空缓冲 → 「暂无异常事件」不伪造", async () => {
    stubRoutes(baseRoutes());
    renderPage();
    expect(await screen.findByTestId("anomaly-block-empty")).toHaveTextContent("暂无异常事件");
  });

  it("异常读取失败 → 错误态", async () => {
    stubRoutes(baseRoutes({ "/api/anomalies": () => jsonResponse({}, 500) }));
    renderPage();
    expect(await screen.findByTestId("anomaly-block-error")).toBeInTheDocument();
  });

  it("指标块渲染 1h KPI + 用量页链接", async () => {
    stubRoutes(baseRoutes({
      "/api/metrics": () => jsonResponse({
        window: "1h", from_ts: null, to_ts: "t",
        totals: { requests: 7, errors: 1, error_rate: 0.142857, tokens_in: 30, tokens_in_cached: 0, tokens_out: 12 },
        by_model: [], by_status: { "2xx": 6, "4xx": 1, "5xx": 0 },
      }),
    }));
    renderPage();
    expect(await screen.findByTestId("metrics-requests")).toHaveTextContent("7");
    expect(screen.getByTestId("metrics-errors")).toHaveTextContent("1");
    expect(screen.getByTestId("metrics-tokens")).toHaveTextContent("30 / 12");
    expect(screen.getByTestId("metrics-usage-link")).toHaveAttribute("href", "#/usage");
  });

  it("指标读取失败 → 错误态", async () => {
    stubRoutes(baseRoutes({ "/api/metrics": () => jsonResponse({}, 503) }));
    renderPage();
    expect(await screen.findByTestId("metrics-block-error")).toBeInTheDocument();
  });
});

describe("StatusPage 能力门控（0.1.9 C）", () => {
  it("capabilities 双 false → 引擎/GPU 面板折叠为「本机未启用」，不渲染空壳", async () => {
    stubRoutes(baseRoutes({
      "/api/status": () => jsonResponse({ name: "atlasfabric", version: "0.1.9", started_at: "", root: "/x", upstreams: 0, requests_total: 0,
        capabilities: { engine_domain: false, gpu: false } }),
    }));
    renderPage();
    expect(await screen.findByTestId("engine-block-offline")).toHaveTextContent("本机未启用");
    expect(await screen.findByTestId("gpu-block-offline")).toHaveTextContent("本机未启用");
    expect(screen.queryByTestId("gpu-mode")).not.toBeInTheDocument();
    expect(screen.queryByTestId("engine-block-empty")).not.toBeInTheDocument();
  });

  it("capabilities 双 true → 面板照常渲染（gpu-mode / 引擎空态）", async () => {
    stubRoutes(baseRoutes({
      "/api/status": () => jsonResponse({ name: "atlasfabric", version: "0.1.9", started_at: "", root: "/x", upstreams: 0, requests_total: 0,
        capabilities: { engine_domain: true, gpu: true } }),
    }));
    renderPage();
    expect(await screen.findByTestId("gpu-mode")).toBeInTheDocument();
    expect(await screen.findByTestId("engine-block-empty")).toBeInTheDocument();
  });

  it("capabilities 缺失（旧网关形）→ 维持现状不折叠", async () => {
    stubRoutes(baseRoutes());
    renderPage();
    expect(await screen.findByTestId("gpu-mode")).toBeInTheDocument();
    expect(await screen.findByTestId("engine-block-empty")).toBeInTheDocument();
  });
});
