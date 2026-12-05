import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { UsagePage } from "./UsagePage";

afterEach(() => {
  vi.unstubAllGlobals();
});

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <UsagePage />
    </QueryClientProvider>,
  );
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const SAMPLE = {
  window: "24h", from_ts: "2026-12-05T09:00:00Z", to_ts: "2026-12-05T11:00:00Z",
  totals: { requests: 12, errors: 2, error_rate: 0.166667, tokens_in: 30, tokens_in_cached: 4, tokens_out: 20 },
  by_model: [{ model: "m1", requests: 10, errors: 2, tokens_in: 30, tokens_in_cached: 4, tokens_out: 20,
               duration_sum_ms: 500, duration_p50_ms: 50, duration_p95_ms: 95, ttft_p50_ms: 20, ttft_p95_ms: 40 }],
  by_status: { "2xx": 10, "4xx": 0, "5xx": 2 },
};

describe("UsagePage（③-3 用量实装）", () => {
  it("KPI 与按模型表渲染（窗口切换重取）", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      if (url.pathname === "/api/metrics") {
        return jsonResponse(url.searchParams.get("window") === "1h"
          ? { ...SAMPLE, window: "1h", totals: { ...SAMPLE.totals, requests: 3 } } : SAMPLE);
      }
      throw new Error(`unexpected fetch: ${url.pathname}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderPage();
    expect(await screen.findByTestId("usage-kpi-requests")).toHaveTextContent("12");
    expect(screen.getByTestId("usage-kpi-errors")).toHaveTextContent("2");
    expect(screen.getByTestId("usage-kpi-errors")).toHaveTextContent("16.67%");
    expect(screen.getByTestId("usage-kpi-tokens-in")).toHaveTextContent("30");
    expect(screen.getByTestId("usage-model-row-m1")).toHaveTextContent("m1");
    expect(screen.getByTestId("usage-model-row-m1")).toHaveTextContent("50 / 95 ms");
    expect(screen.getByTestId("usage-status-dist")).toHaveTextContent("2xx=10");
    expect(screen.getByTestId("usage-status-dist")).not.toHaveTextContent("4xx=0");

    await userEvent.click(screen.getByTestId("usage-window-1h"));
    expect(await screen.findByTestId("usage-kpi-requests")).toHaveTextContent("3");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("空窗口 → 「暂无数据」，不画 0 冒充", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({
      ...SAMPLE, totals: { requests: 0, errors: 0, error_rate: 0, tokens_in: 0, tokens_in_cached: 0, tokens_out: 0 },
      by_model: [], by_status: { "2xx": 0, "4xx": 0, "5xx": 0 },
    })));
    renderPage();
    expect(await screen.findByTestId("usage-empty")).toHaveTextContent("暂无数据");
    expect(screen.queryByTestId("usage-kpi")).not.toBeInTheDocument();
  });

  it("网关失败 → 错误态（不冒充数据）", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ error: "x" }, 503)));
    renderPage();
    expect(await screen.findByTestId("usage-error")).toHaveTextContent("读取失败");
    expect(screen.queryByTestId("usage-model-table")).not.toBeInTheDocument();
  });
});
