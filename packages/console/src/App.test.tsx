import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App";

// 产品控制台契约（实施计划 Task 5）：heading 改「AtlasFabric Console」，
// dist 版本 footer 契约保留（§5.2「版本可见」——人眼可辨静默陈旧）。
// App 组合 ProductPage 会发起网关请求：统一 stub 空 payload，只保骨架断言。
afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

describe("App", () => {
  it("renders console shell with dist version footer", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/api/status") {
        return jsonResponse({ name: "atlasfabric", version: "0.0.0", started_at: "", root: "", upstreams: 0, requests_total: 0 });
      }
      if (path === "/admin/upstreams") return jsonResponse({ revision: 0, upstreams: {} });
      if (path === "/admin/keys") return jsonResponse({ revision: 0, keys: [] });
      return jsonResponse({}, 404);
    }));
    render(<App />);
    expect(screen.getByRole("heading", { name: "AtlasFabric Console" })).toBeInTheDocument();
    const footer = screen.getByTestId("dist-version");
    expect(footer).toHaveTextContent(/dist \d+\.\d+\.\d+/);
  });
});
