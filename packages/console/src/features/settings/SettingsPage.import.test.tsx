import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SettingsPage } from "./SettingsPage";

/* 0.1.6 终审 I4/I7：配置导入卡挂载在**出货的**产品设置路由（SettingsPage），
 * 与岛设置页共享 ImportCard；确认导入绑定预览指纹（expected_fingerprint）；
 * 路径再编辑即作废预览（UI 侧失效）。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const PREVIEW_OK = {
  source_fingerprint: "fp-page-1",
  upstreams: [
    { name: "relay-a", base_url: "https://relay-a.example", models: ["model-a"], has_key: true },
  ],
  keys: { count: 1, migratable: false, note: "IF security.db 仅存 digest" },
  conflicts: [],
  unparseable: [],
  invalid: [],
  skipped: [],
};

afterEach(() => {
  vi.unstubAllGlobals();
});

function fetchRouter(route: (path: string, init?: RequestInit) => Response | Promise<Response>) {
  return vi.fn(async (url: string | URL, init?: RequestInit) => {
    const path = typeof url === "string" ? url : url.pathname + url.search;
    return route(path, init);
  });
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <SettingsPage />
    </QueryClientProvider>,
  );
}

describe("SettingsPage 配置导入卡（出货路由）", () => {
  it("预览后确认导入：apply 携带 expected_fingerprint（I7 绑定）", async () => {
    const user = userEvent.setup();
    const applyCalls: Array<Record<string, unknown>> = [];
    const f = fetchRouter((path, init) => {
      if (path === "/admin/keys") return jsonResponse({ revision: 1, keys: [] });
      if (path === "/admin/import/preview") return jsonResponse(PREVIEW_OK);
      if (path === "/admin/import/apply") {
        applyCalls.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
        return jsonResponse({ status: "applied", imported_upstreams: ["relay-a"], skipped: [], fingerprint: "fp-page-1" });
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await user.type(screen.getByLabelText("IF 配置根路径"), "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText("relay-a")).toBeTruthy());
    await user.click(screen.getByRole("button", { name: "确认导入" }));
    await waitFor(() => expect(screen.getByText(/已导入/)).toBeTruthy());
    expect(applyCalls[0]).toEqual({
      source_path: "/tmp/ifroot",
      confirmed: true,
      overwrite: false,
      expected_fingerprint: "fp-page-1",
    });
  });

  it("路径再编辑 → 预览与裁决作废（I7 UI 失效）", async () => {
    const user = userEvent.setup();
    const f = fetchRouter((path) => {
      if (path === "/admin/keys") return jsonResponse({ revision: 1, keys: [] });
      if (path === "/admin/import/preview") return jsonResponse(PREVIEW_OK);
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    const input = screen.getByLabelText("IF 配置根路径");
    await user.type(input, "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText("relay-a")).toBeTruthy());
    await user.type(input, "x"); // 源变了 → 旧预览必须失效
    await waitFor(() => expect(screen.queryByText("relay-a")).toBeNull());
  });

  it("409 冲突清单呈现，覆盖导入显式再按（与岛页同契约）", async () => {
    const user = userEvent.setup();
    const applyCalls: Array<Record<string, unknown>> = [];
    const f = fetchRouter((path, init) => {
      if (path === "/admin/keys") return jsonResponse({ revision: 1, keys: [] });
      if (path === "/admin/import/preview") return jsonResponse(PREVIEW_OK);
      if (path === "/admin/import/apply") {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        applyCalls.push(body);
        if (body.overwrite !== true) return jsonResponse({ error: "import_conflict", conflicts: [{ name: "relay-a", kind: "upstream", reason: "同名 upstream 内容不同（base_url/models/密钥）" }] }, 409);
        return jsonResponse({ status: "applied", imported_upstreams: ["relay-a"], skipped: [], fingerprint: "fp-page-1" });
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await user.type(screen.getByLabelText("IF 配置根路径"), "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText("relay-a")).toBeTruthy());
    await user.click(screen.getByRole("button", { name: "确认导入" }));
    await waitFor(() => expect(screen.getByText(/同名 upstream 内容不同/)).toBeTruthy());
    expect(applyCalls).toHaveLength(1); // 不自动重试
    await user.click(screen.getByRole("button", { name: "覆盖导入" }));
    await waitFor(() => expect(screen.getByText(/已导入/)).toBeTruthy());
    expect(applyCalls[1].overwrite).toBe(true);
  });
});
