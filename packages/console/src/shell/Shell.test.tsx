import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { Shell } from "./Shell";

afterEach(() => {
  vi.unstubAllGlobals();
  window.location.hash = "";
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

/** Shell 测试统一 stub：status 页请求空 payload，其余 404。 */
function stubGateway(caps?: { engine_domain: boolean; gpu: boolean }) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
    if (path === "/api/status") {
      return jsonResponse({ name: "atlasfabric", version: "0.1.2", started_at: "", root: "", upstreams: 0, requests_total: 0, ...(caps ? { capabilities: caps } : {}) });
    }
    return jsonResponse({}, 404);
  }));
}


function renderWithProviders(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe("Shell", () => {
  it("六区导航渲染（.47 能力对照基准标签）", () => {
    stubGateway();
    renderWithProviders(<Shell />);
    for (const zone of ["状态", "模型", "请求", "用量", "路由", "配置"]) {
      expect(screen.getByRole("button", { name: zone })).toBeInTheDocument();
    }
  });

  it("点击导航切换内容区（hash 深链语义）", async () => {
    stubGateway();
    const user = userEvent.setup();
    renderWithProviders(<Shell />);
    await user.click(screen.getByRole("button", { name: "路由" }));
    expect(window.location.hash).toBe("#/routing");
  });

  it("次级区五路由皆真实页（建设中徽章全撤，W4）", () => {
    stubGateway();
    renderWithProviders(<Shell />);
    for (const name of ["云端", "安全", "异常", "能力包", "向导"]) {
      const btn = screen.getByRole("button", { name: new RegExp(name) });
      expect(btn).not.toHaveTextContent("建设中");
    }
  });

  it("向导路由挂载 WizardPanel；options 不可达时明示加载失败（fail-closed）", async () => {
    stubGateway();
    const user = userEvent.setup();
    renderWithProviders(<Shell />);
    await user.click(screen.getByRole("button", { name: /向导/ }));
    expect(await screen.findByText("部署向导")).toBeInTheDocument();
    expect(await screen.findByText(/向导选项加载失败/)).toBeInTheDocument();
    expect(window.location.hash).toBe("#/wizard");
  });

  it("dist 版本 footer 契约保留（版本可见）", () => {
    stubGateway();
    renderWithProviders(<Shell />);
    expect(screen.getByTestId("dist-version")).toHaveTextContent(/dist \d+\.\d+\.\d+/);
  });

  it("heading 契约保留：AtlasFabric Console", () => {
    stubGateway();
    renderWithProviders(<Shell />);
    expect(screen.getByRole("heading", { name: "AtlasFabric Console" })).toBeInTheDocument();
  });
});

describe("Shell 能力门控（0.1.9 C）", () => {
  it("engine_domain=false → 能力包/向导折叠为「本机未启用」，不挂面板", async () => {
    stubGateway({ engine_domain: false, gpu: false });
    const user = userEvent.setup();
    renderWithProviders(<Shell />);
    await user.click(screen.getByRole("button", { name: /能力包/ }));
    expect(await screen.findByTestId("packs-offline")).toHaveTextContent("本机未启用");
    await user.click(screen.getByRole("button", { name: /向导/ }));
    expect(await screen.findByTestId("wizard-offline")).toHaveTextContent("本机未启用");
    expect(screen.queryByText("部署向导")).not.toBeInTheDocument();
  });

  it("engine_domain=true → 面板照常挂载（向导真挂 WizardPanel）", async () => {
    stubGateway({ engine_domain: true, gpu: true });
    const user = userEvent.setup();
    renderWithProviders(<Shell />);
    await user.click(screen.getByRole("button", { name: /向导/ }));
    expect(await screen.findByText("部署向导")).toBeInTheDocument();
    expect(screen.queryByTestId("wizard-offline")).not.toBeInTheDocument();
  });
});

describe("C1 命名清理（0.1.9 Task 7）", () => {
  it("index.html <title> = AtlasFabric Console（产品自命名不残留 IF）", () => {
    const html = readFileSync("index.html", "utf-8");
    expect(html).toContain("<title>AtlasFabric Console</title>");
    expect(html).not.toContain("InferFabric Console");
  });
});
