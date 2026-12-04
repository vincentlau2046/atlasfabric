import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StatusPage } from "./StatusPage";

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <StatusPage />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

describe("StatusPage", () => {
  it("网关状态块渲染（版本/数据根/上游数/累计请求）", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      jsonResponse({ name: "atlasfabric", version: "0.1.2", started_at: "2026-12-04T08:00:00Z", root: "/home/x/.atlasfabric", upstreams: 12, requests_total: 42 })));
    renderPage();
    expect(await screen.findByTestId("status-version")).toHaveTextContent("0.1.2");
    expect(screen.getByTestId("status-root")).toHaveTextContent("/home/x/.atlasfabric");
    expect(screen.getByTestId("status-upstreams")).toHaveTextContent("12");
    expect(screen.getByTestId("status-requests")).toHaveTextContent("42");
  });

  it("块级建设中：引擎生命周期/GPU/运维操作标阶段③-2，异常/指标标阶段③-3", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      jsonResponse({ name: "atlasfabric", version: "0.1.2", started_at: "", root: "", upstreams: 0, requests_total: 0 })));
    renderPage();
    await screen.findByTestId("status-version");
    for (const id of ["uc-engine", "uc-gpu", "uc-ops"]) {
      const block = screen.getByTestId(id);
      expect(block).toHaveTextContent("建设中");
      expect(block).toHaveTextContent("阶段③-2");
    }
    for (const id of ["uc-anomaly", "uc-metrics"]) {
      const block = screen.getByTestId(id);
      expect(block).toHaveTextContent("建设中");
      expect(block).toHaveTextContent("阶段③-3");
    }
  });

  it("网关不可达 → 错误态文案，不冒充数据", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({}, 500)));
    renderPage();
    expect(await screen.findByTestId("status-error")).toBeInTheDocument();
  });
});
