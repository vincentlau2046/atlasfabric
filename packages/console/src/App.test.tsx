import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App";

// 新壳契约（③-1）：heading + dist footer 保留；未知 hash 落状态页；
// 深链 #/models 直接渲染模型页。
afterEach(() => {
  vi.unstubAllGlobals();
  window.location.hash = "";
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function stubGateway() {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
    if (path === "/api/status") {
      return jsonResponse({ name: "atlasfabric", version: "0.0.0", started_at: "", root: "", upstreams: 0, requests_total: 0 });
    }
    if (path === "/admin/profiles") return jsonResponse({ revision: 0, profiles: {} });
    if (path === "/admin/bindings") return jsonResponse({ revision: 0, bindings: {} });
    if (path === "/api/requests") return jsonResponse({ requests: [] });
    if (path === "/admin/keys") return jsonResponse({ revision: 0, keys: [] });
    return jsonResponse({}, 404);
  }));
}


function renderWithProviders(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe("App", () => {
  it("renders shell with heading and dist version footer", () => {
    stubGateway();
    renderWithProviders(<App />);
    expect(screen.getByRole("heading", { name: "AtlasFabric Console" })).toBeInTheDocument();
    expect(screen.getByTestId("dist-version")).toHaveTextContent(/dist \d+\.\d+\.\d+/);
  });

  it("未知 hash 落网关总览（默认区，不白屏；S6 六区 IA）", () => {
    stubGateway();
    window.location.hash = "#/no-such";
    renderWithProviders(<App />);
    expect(screen.getByRole("button", { name: "网关总览" })).toHaveClass("is-active");
  });

  it("深链 #/models 重定向本地推理（S6 旧路由兼容）", async () => {
    stubGateway();
    window.location.hash = "#/models";
    renderWithProviders(<App />);
    expect(await screen.findByTestId("workbench-local")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "本地推理" })).toHaveClass("is-active");
    expect(window.location.hash).toBe("#/local");
  });

  it("点击导航切换 zone（hash 变更）", async () => {
    stubGateway();
    const user = userEvent.setup();
    renderWithProviders(<App />);
    await user.click(screen.getByRole("button", { name: "用量观测" }));
    expect(window.location.hash).toBe("#/usage");
  });
});

// W1 · T-21（FR-21）：带参数深链直达工作台（path/params 拆分兼容钉）。
describe("W1 参数化深链", () => {
  it("#/usage?window=day 直接渲染用量工作台（问号不炸 Shell 查找）", async () => {
    stubGateway();
    window.location.hash = "#/usage?window=day";
    renderWithProviders(<App />);
    await screen.findByTestId("workbench-usage");
    expect(screen.getByRole("button", { name: "用量观测" })).toHaveClass("is-active");
  });

  it("刷新（重渲染）保持带参深链解析", async () => {
    stubGateway();
    window.location.hash = "#/pools?pool=fabric-a";
    renderWithProviders(<App />);
    await screen.findByTestId("workbench-pools");
  });
});
