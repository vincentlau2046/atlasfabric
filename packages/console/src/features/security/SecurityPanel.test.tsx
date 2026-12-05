import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { SecurityStatus } from "../../api/security";
import { SecurityPanel } from "./SecurityPanel";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

afterEach(() => vi.unstubAllGlobals());

const baseStatus: SecurityStatus = {
  active: true, policy: "all", enforced: true, key_count: 2, password_set: false,
  keys: [
    { id: "k1", name: "app-a", created_at: "2026-12-01" },
    { id: "k2", name: "app-b", created_at: "2026-12-02" },
  ],
};

function statusOf(body: SecurityStatus) {
  return () => jsonResponse(body);
}

/** fetch 路由器：按 path 分派 + 记录 (path, init)。 */
function fetchRouter(routes: Record<string, (init?: RequestInit) => Response>) {
  const calls: Array<{ path: string; init?: RequestInit }> = [];
  const fn = vi.fn(async (url: string | URL, init?: RequestInit) => {
    const path = typeof url === "string" ? url : url.pathname;
    calls.push({ path, init });
    const handler = routes[path];
    if (!handler) return jsonResponse({ error: `unexpected ${path}` }, 404);
    return handler(init);
  });
  return { fn, calls };
}

function renderPanel() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <SecurityPanel />
    </QueryClientProvider>,
  );
}

describe("SecurityPanel（P1b security island）", () => {
  it("三态分立渲染：active/policy/enforced；off 是免密措辞（诚实呈现）", async () => {
    const { fn } = fetchRouter({
      "/admin/security/status": statusOf({ ...baseStatus, policy: "off", enforced: false }),
    });
    vi.stubGlobal("fetch", fn);
    renderPanel();
    expect(await screen.findByText("密钥存储可用")).toBeInTheDocument();
    expect(screen.getByText(/本机免密推理，无 key 门禁/)).toBeInTheDocument();
    expect(screen.getByText("未拦截")).toBeInTheDocument();
  });

  it("吊销：POST keys/revoke 带 id，随后重读 status", async () => {
    let statusReads = 0;
    const { fn, calls } = fetchRouter({
      "/admin/security/status": () => { statusReads += 1; return jsonResponse(baseStatus); },
      "/admin/security/keys/revoke": () => jsonResponse({ status: "ok" }),
    });
    vi.stubGlobal("fetch", fn);
    renderPanel();
    const revokeButtons = await screen.findAllByRole("button", { name: "吊销" });
    await userEvent.click(revokeButtons[0]!);
    await waitFor(() => {
      const revoke = calls.find((c) => c.path === "/admin/security/keys/revoke");
      expect(revoke).toBeDefined();
      expect(JSON.parse(String(revoke!.init?.body))).toEqual({ id: "k1" });
    });
    await waitFor(() => expect(statusReads).toBeGreaterThanOrEqual(2));
  });

  it("最后一把 key 吊销先 confirm；拒绝则不发请求", async () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    const { fn, calls } = fetchRouter({
      "/admin/security/status": statusOf({ ...baseStatus, key_count: 1, keys: [baseStatus.keys[0]!] }),
      "/admin/security/keys/revoke": () => jsonResponse({ status: "ok" }),
    });
    vi.stubGlobal("fetch", fn);
    renderPanel();
    await userEvent.click(await screen.findByRole("button", { name: "吊销" }));
    expect(confirmSpy).toHaveBeenCalledOnce();
    expect(calls.some((c) => c.path === "/admin/security/keys/revoke")).toBe(false);
  });

  it("创建密钥 → 一次性明文回显；关闭即从 DOM 清除", async () => {
    const { fn } = fetchRouter({
      "/admin/security/status": statusOf(baseStatus),
      "/admin/security/keys": () =>
        jsonResponse({ status: "ok", key: "PLAIN-ONE-TIME", name: "new-key", note: "n" }),
    });
    vi.stubGlobal("fetch", fn);
    renderPanel();
    await userEvent.type(await screen.findByPlaceholderText(/key 名称/), "new-key");
    await userEvent.click(screen.getByRole("button", { name: "创建密钥" }));
    const token = await screen.findByText("PLAIN-ONE-TIME");
    expect(token).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "已保存，关闭" }));
    await waitFor(() => expect(screen.queryByText("PLAIN-ONE-TIME")).not.toBeInTheDocument());
  });

  it("关闭新策略：POST enable {enforce:false} 并重读 status", async () => {
    let statusReads = 0;
    const { fn, calls } = fetchRouter({
      "/admin/security/status": () => { statusReads += 1; return jsonResponse(baseStatus); },
      "/admin/security/enable": () =>
        jsonResponse({ status: "ok", policy: "off", enforced: false }),
    });
    vi.stubGlobal("fetch", fn);
    renderPanel();
    await userEvent.click(await screen.findByRole("button", { name: "关闭新策略" }));
    await waitFor(() => {
      const enable = calls.find((c) => c.path === "/admin/security/enable");
      expect(enable).toBeDefined();
      expect(JSON.parse(String(enable!.init?.body))).toEqual({ enforce: false });
    });
    await waitFor(() => expect(statusReads).toBeGreaterThanOrEqual(2));
  });

  it("401 → 统一提示（不自动重试写请求）", async () => {
    const { fn } = fetchRouter({
      "/admin/security/status": () => jsonResponse({ error: "unauthorized" }, 401),
    });
    vi.stubGlobal("fetch", fn);
    renderPanel();
    expect(await screen.findByText(/401：请求被拒绝/)).toBeInTheDocument();
  });
});
