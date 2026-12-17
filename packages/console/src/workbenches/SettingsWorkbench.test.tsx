/* S7-⑥ 系统设置工作台（O5 设计 §3.6）：鉴权 all|off + sk-af-* 签发/吊销
 * （一键填试验台内存会话 S7-⑦）+ 三协议免摩擦试验台 + 默认折叠高级诊断。 */
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { getTelemetryKey, setTelemetryKey } from "./telemetryKey";
import { SettingsWorkbench } from "./SettingsWorkbench";

afterEach(() => {
  vi.unstubAllGlobals();
  setTelemetryKey(null);
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function stubAll(opts: {
  security?: unknown;
  posts?: { path: string; body: unknown }[];
  infer?: (path: string) => Response;
} = {}) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
    const path = url.pathname;
    const method = init?.method ?? "GET";
    if (method === "POST") opts.posts?.push({ path, body: init?.body ? JSON.parse(String(init.body)) : null });
    if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
    if (path === "/admin/security/status") return jsonResponse(opts.security ?? {
      active: true, policy: "all", enforced: true, key_count: 1, effective_keys: 1,
      keys: [{ id: "k1", name: "default", created_at: "2026-12-01" }],
    });
    if (path === "/admin/security/keys" && method === "POST") {
      return jsonResponse({ key: "sk-af-new-issued", id: "k2" });
    }
    if (path === "/admin/keys") return jsonResponse({ revision: 1, keys: [{ id: "k1", ref: "keys/k1" }] });
    if (path === "/admin/config/version") {
      return jsonResponse({ instance: "i", config_version: "c", revisions: {}, integrity: {} });
    }
    if (path === "/v1/chat/completions" || path === "/v1/messages" || path === "/v1/responses") {
      return opts.infer ? opts.infer(path) : jsonResponse({ choices: [{ message: { content: "pong" } }] });
    }
    if (path === "/admin/ops/reconcile" || path === "/admin/ops/reset") {
      return jsonResponse({ actions: [], stopped: [] });
    }
    return jsonResponse({}, 404);
  }));
}

function renderBench() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><SettingsWorkbench /></QueryClientProvider>);
}

describe("S7-⑥ 鉴权与密钥", () => {
  it("鉴权三态徽标 + 签发一次性回显 + 一键填试验台内存会话", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubAll({ posts });
    const user = userEvent.setup();
    renderBench();
    expect(await screen.findByTestId("settings-auth-badges")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId("settings-key-create")).toBeInTheDocument());
    await user.click(screen.getByTestId("settings-key-create"));
    const reveal = await screen.findByTestId("settings-key-reveal");
    expect(reveal.textContent).toContain("sk-af-new-issued");
    expect(posts.some((p) => p.path === "/admin/security/keys")).toBe(true);
    // 一键填入：试验台密钥 + 观测内存会话（S7-⑦ 钥匙面同源）
    await user.click(screen.getByTestId("settings-key-fill"));
    expect((screen.getByTestId("try-key") as HTMLInputElement).value).toBe("sk-af-new-issued");
    expect(getTelemetryKey()).toBe("sk-af-new-issued");
  });

  it("吊销带确认（最后一把警示）→ POST revoke", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubAll({ posts });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("settings-auth-badges");
    await waitFor(() => expect(screen.getByTestId("settings-key-revoke-k1")).toBeInTheDocument());
    await user.click(screen.getByTestId("settings-key-revoke-k1"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/security/keys/revoke")).toBe(true));
  });
});

describe("S7-⑥ 三协议试验台", () => {
  it("chat（默认）/messages/responses 三协议端点与请求体形态切换", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubAll({ posts });
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("settings-auth-badges");
    await user.type(screen.getByTestId("try-key"), "sk-t");
    await user.type(screen.getByTestId("try-model"), "demo-model");
    await user.type(screen.getByTestId("try-prompt"), "ping");
    // 默认 chat
    await user.click(screen.getByTestId("try-send"));
    await waitFor(() => expect(screen.getByTestId("try-output").textContent).toContain("pong"));
    expect(posts.some((p) => p.path === "/v1/chat/completions"
      && typeof (p.body as Record<string, unknown>).messages === "object")).toBe(true);
    // messages（anthropic 形）
    await user.click(screen.getByTestId("try-proto-messages"));
    await user.click(screen.getByTestId("try-send"));
    await waitFor(() => {
      const body = posts.filter((p) => p.path === "/v1/messages")[0]?.body as Record<string, unknown>;
      expect(body?.max_tokens).toBe(256);
    });
    // responses（input 形）
    await user.click(screen.getByTestId("try-proto-responses"));
    await user.click(screen.getByTestId("try-send"));
    await waitFor(() => {
      const body = posts.filter((p) => p.path === "/v1/responses")[0]?.body as Record<string, unknown>;
      expect(typeof body?.input === "string").toBe(true);
    });
  });

  it("错误响应如实浮出（不吞 401/网关宕机）", async () => {
    stubAll({ infer: () => jsonResponse({ error: { message: "invalid_api_key" } }, 401) });
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("settings-auth-badges");
    await user.type(screen.getByTestId("try-key"), "sk-bad");
    await user.type(screen.getByTestId("try-model"), "m");
    await user.type(screen.getByTestId("try-prompt"), "ping");
    await user.click(screen.getByTestId("try-send"));
    expect(await screen.findByTestId("try-error")).toHaveTextContent("401");
  });
});

describe("S7-⑥ 高级诊断（默认折叠）", () => {
  it("默认折叠（integrity/导入/reconcile 不可见）→ 展开后诊断与运维动作在位", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubAll({ posts });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("settings-auth-badges");
    expect(screen.queryByTestId("integrity-card")).toBeNull();
    expect(screen.queryByTestId("settings-advanced")).toBeNull();
    await user.click(screen.getByTestId("settings-advanced-toggle"));
    const advanced = await screen.findByTestId("settings-advanced");
    expect(advanced.textContent).toContain("配置完整性");
    expect(advanced.textContent).toContain("reconcile");
    await user.click(screen.getByTestId("settings-ops-reconcile"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/ops/reconcile")).toBe(true));
    await user.click(screen.getByTestId("settings-ops-reset"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/ops/reset")).toBe(true));
  });
});


/* ── Q05 导入深链（0.1.42 T1b）：#/settings?import=1 → 高级诊断自动展开 ── */
describe("Q05 导入配置深链", () => {
  it("#/settings?import=1 → settings-advanced 自动展开（ImportCard 可见）", async () => {
    window.location.hash = "#/settings?import=1";
    stubAll();
    renderBench();
    expect(await screen.findByTestId("settings-advanced")).toBeInTheDocument();
    window.location.hash = "";
  });
});
