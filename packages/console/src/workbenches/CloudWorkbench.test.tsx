/* S7-④ 云端接入工作台（O5 设计 §3.4）：Master-Detail（cloud 厂商 + O4 OAuth
 * 账号池 + profiles/bindings 兼容项）+ 预设快添抽屉 + 启用/探测/保存 +
 * api_key|oauth 双凭据表单 + 可路由模型勾选网格（拉取/手输/短别名）。 */
import { render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CloudWorkbench } from "./CloudWorkbench";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const PROVIDERS = {
  providers: [
    {
      name: "prov-a", enabled: true, display_name: "Provider A（合成示例）",
      preset_id: "synth-a", openai_base: "https://a.example/v1",
      anthropic_base: "https://a.example/anthropic",
      enabled_models: ["m1", "m2"],
      model_specs: [{ id: "m1" }, { id: "m2" }, { id: "m3" }],
      aliases: { "short-1": "m1" },
      key_env_var: "AF_KEY_PROV_A", key_env_set: true, key_source: "env",
      candidates: [], routable_count: 2, model_count: 3,
      config_fingerprint: "fp-1",
    },
  ],
  models: [
    { provider: "prov-a", model_id: "m1", openai_available: true, anthropic_available: true },
    { provider: "prov-a", model_id: "m2", openai_available: true, anthropic_available: false },
  ],
  total_cloud_models: 2,
};

const PROFILES = {
  revision: 2,
  profiles: {
    "if-legacy": {
      kind: "cloud", models: ["legacy-m"], credential_ref: null,
      ingress: { openai: true, anthropic: false }, enabled: false,
      source: "if-import", note: "IF 导入兼容项",
    },
  },
};

const OAUTH_ACCOUNTS = {
  accounts: [
    { account_id: "acc-1", provider: "codex", expired: false, expires_at: 1765300000, has_refresh: true },
    { account_id: "acc-2", provider: "codex", expired: true, expires_at: 1700000000, has_refresh: true },
  ],
};

const QUOTA = {
  generated_at: "2026-12-12T00:00:00Z", window_ttl_s: 60,
  providers: {
    codex: {
      preset_id: null, probe: null,
      accounts: [{ account_id: "acc-1", expired: false, window: { primary_used_percent: 42, secondary_used_percent: 10 } }],
    },
    "prov-a": { preset_id: "synth-a", probe: { balance: "12.34（合成）" }, accounts: [] },
  },
};

function stubAll(posts?: { path: string; body: unknown }[], _puts?: unknown[]) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
    const path = url.pathname;
    const method = init?.method ?? "GET";
    if (method === "POST" || method === "DELETE") {
      posts?.push({ path, body: init?.body ? JSON.parse(String(init.body)) : null });
    }
    if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
    if (path === "/admin/cloud/providers") {
      if (method === "GET") return jsonResponse(PROVIDERS);
      return jsonResponse({ ok: true });
    }
    if (path === "/admin/profiles") return jsonResponse(PROFILES);
    if (path === "/admin/bindings") return jsonResponse({ revision: 1, bindings: {} });
    if (path === "/admin/oauth/accounts") return jsonResponse(OAUTH_ACCOUNTS);
    if (path === "/admin/quota") return jsonResponse(QUOTA);
    if (path === "/admin/cloud/presets") {
      return jsonResponse({ presets: [{ id: "synth-a", display_name: "Provider A（合成示例）", openai_base: "https://a.example/v1", model_count: 3 }] });
    }
    if (path === "/admin/cloud/provider-test") {
      return jsonResponse({ ok: true, key_set: true, results: [{ status: "ok", pass: true, message: "连通正常" }] });
    }
    if (path === "/admin/cloud/provider-models") return jsonResponse({ ok: true });
    if (path === "/admin/cloud/provider-update") return jsonResponse({ ok: true });
    if (path === "/admin/oauth/login" && method === "POST") {
      return jsonResponse({ flow_id: "flow-1", user_code: "ABCD-1234", verification_uri: "https://example.dev", status: "pending" });
    }
    return jsonResponse({}, 404);
  }));
}

function renderBench() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><CloudWorkbench /></QueryClientProvider>);
}

describe("S7-④ Master-Detail 左列表", () => {
  it("cloud 厂商 + OAuth 账号池 + profiles 兼容项三段渲染", async () => {
    stubAll();
    renderBench();
    const list = await screen.findByTestId("cloud-list");
    await waitFor(() => {
      expect(within(list).getByTestId("cloud-item-prov-a")).toBeInTheDocument();
      expect(within(list).getByTestId("cloud-oauth-codex")).toBeInTheDocument();
      expect(within(list).getByTestId("cloud-profile-if-legacy")).toBeInTheDocument();
    });
  });
});

describe("S7-④ 右侧编辑区（api_key 形）", () => {
  it("启用开关/探测/保存（fingerprint CAS）+ 可路由模型勾选网格（短别名展示）", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubAll(posts);
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-detail-prov-a");
    // 启用开关翻转 → provider-update
    await user.click(screen.getByTestId("cloud-enabled-prov-a"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/provider-update"
      && (p.body as Record<string, unknown>).enabled === false)).toBe(true));
    // 探测
    await user.click(screen.getByTestId("cloud-probe-prov-a"));
    expect(await screen.findByTestId("cloud-probe-result-prov-a")).toHaveTextContent("连通正常");
    // 可路由模型网格：m1/m2 勾选态 + m3 未勾选 + 短别名 short-1
    const grid = screen.getByTestId("cloud-models-prov-a");
    expect(grid.textContent).toContain("short-1");
    const m1 = screen.getByTestId("cloud-model-check-prov-a-m1") as HTMLInputElement;
    const m3 = screen.getByTestId("cloud-model-check-prov-a-m3") as HTMLInputElement;
    expect(m1.checked).toBe(true);
    expect(m3.checked).toBe(false);
    await user.click(m3);   // enable m3
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/provider-models"
      && (p.body as Record<string, unknown>).action === "enable")).toBe(true));
    // 保存（fingerprint CAS）
    await user.type(screen.getByTestId("cloud-openai-base-prov-a"), "9");
    await user.click(screen.getByTestId("cloud-save-prov-a"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/provider-update"
      && (p.body as Record<string, unknown>).expected_config_fingerprint === "fp-1")).toBe(true));
  });

  it("手输新增可路由模型（add 动作）", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubAll(posts);
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-detail-prov-a");
    await user.type(screen.getByTestId("cloud-model-add-input-prov-a"), "m-new");
    await user.click(screen.getByTestId("cloud-model-add-prov-a"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/provider-models"
      && (p.body as Record<string, unknown>).action === "add"
      && (p.body as Record<string, unknown>).model === "m-new")).toBe(true));
  });
});

describe("S7-④ OAuth 凭据表单", () => {
  it("OAuth 账号掩码清单 + 配额摘要 + 绑定新账号（device flow）", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubAll(posts);
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("cloud-oauth-codex"));
    const detail = await screen.findByTestId("cloud-oauth-detail-codex");
    expect(detail.textContent).toContain("acc-1");
    expect(detail.textContent).toContain("acc-2");
    expect(detail.textContent).toContain("42");   // 配额摘要（5h 窗已用 %）
    await user.click(screen.getByTestId("cloud-oauth-bind-codex"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/oauth/login")).toBe(true));
    expect(await screen.findByTestId("cloud-oauth-flow")).toHaveTextContent("ABCD-1234");
  });
});

describe("S7-④ 预设快添抽屉", () => {
  it("+ 添加接入源 → 预设快添（preset + api_key POST）与手填形态", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubAll(posts);
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("cloud-list");
    await user.click(screen.getByTestId("cloud-add-source"));
    const drawer = await screen.findByTestId("cloud-add-drawer");
    expect(within(drawer).getByText("Provider A（合成示例）")).toBeInTheDocument();
    await user.type(screen.getByTestId("cloud-add-preset-key"), "sk-preset");
    await user.click(screen.getByTestId("cloud-add-preset-apply"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/providers"
      && (p.body as Record<string, unknown>).preset === "synth-a")).toBe(true));
    // 手填形态
    await user.type(screen.getByTestId("cloud-add-manual-name"), "prov-b");
    await user.type(screen.getByTestId("cloud-add-manual-openai"), "https://b.example/v1");
    await user.type(screen.getByTestId("cloud-add-manual-key"), "sk-b");
    await user.click(screen.getByTestId("cloud-add-manual-apply"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/providers"
      && (p.body as Record<string, unknown>).name === "prov-b")).toBe(true));
  });
});
