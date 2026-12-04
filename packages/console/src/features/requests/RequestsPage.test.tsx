import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RequestsPage } from "./RequestsPage";

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <RequestsPage />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const ROWS = [
  { ts: "2026-12-04T08:00:00Z", route: "/v1/chat/completions", model: "demo", upstream: "u1", status: 200, duration_ms: 120, request_bytes: 10, response_bytes: 20, error: null },
  { ts: "2026-12-04T08:01:00Z", route: "/v1/messages", model: "demo", upstream: "u1", status: 401, duration_ms: 5, request_bytes: 10, response_bytes: 0, error: "invalid_api_key" },
];

describe("RequestsPage", () => {
  it("行渲染：时间/路由/模型/上游/状态/耗时，错误行可见", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ requests: ROWS })));
    renderPage();
    expect(await screen.findByTestId("req-table")).toBeInTheDocument();
    expect(screen.getByText("/v1/chat/completions")).toBeInTheDocument();
    expect(screen.getByText("/v1/messages")).toBeInTheDocument();
    expect(screen.getByText("invalid_api_key")).toBeInTheDocument();
    expect(screen.getByText("120")).toBeInTheDocument();
  });

  it("空库 → 空态文案", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ requests: [] })));
    renderPage();
    expect(await screen.findByTestId("req-empty")).toBeInTheDocument();
  });

  it("刷新按钮重新取数", async () => {
    const f = vi.fn(async () => jsonResponse({ requests: ROWS }));
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("req-table");
    const calls = f.mock.calls.length;
    await userEvent.setup().click(screen.getByTestId("req-refresh"));
    expect(f.mock.calls.length).toBeGreaterThan(calls);
  });
});
