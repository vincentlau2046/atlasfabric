/* S7-④ 云端接入工作台（O5 设计 §3.4）：Master-Detail（cloud 厂商 + O4 OAuth
 * 账号池 + profiles/bindings 兼容项）+ 预设快添抽屉 + 启用/探测/保存 +
 * api_key|oauth 双凭据表单 + 可路由模型勾选网格（拉取/手输/短别名）。 */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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
    // 可路由模型网格：声明面锁定（S7i-5 核出语义）+ 短别名 short-1
    const grid = screen.getByTestId("cloud-models-prov-a");
    expect(grid.textContent).toContain("short-1");
    expect(screen.getByTestId("cloud-model-locked-prov-a-m1")).toBeInTheDocument();
    expect(screen.queryByTestId("cloud-model-check-prov-a-m1")).toBeNull();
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
    await user.type(screen.getByTestId("cloud-add-preset-key-synth-a"), "sk-preset");
    await user.click(screen.getByTestId("cloud-add-preset-apply-synth-a"));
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

/* ── S7i（安全评审十批）：CloudWorkbench 凭据与 CAS 纪律收口 ── */

/** 可变指纹基座：两轮 GET 间服务端状态推进（S7i-3/4 冲突与过期场景）。 */
function stubTwoRound(firstFp: string, secondFp: string, updateStatus = 409) {
  let gets = 0;
  const posts: { path: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
    const path = url.pathname;
    const method = init?.method ?? "GET";
    const fp = gets === 0 ? firstFp : secondFp;
    if (method === "POST") posts.push({ path, body: init?.body ? JSON.parse(String(init.body)) : null });
    if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
    if (path === "/admin/cloud/providers") {
      gets += 1;
      return jsonResponse({ ...PROVIDERS, providers: [{ ...PROVIDERS.providers[0], config_fingerprint: fp }] });
    }
    if (path === "/admin/profiles") return jsonResponse(PROFILES);
    if (path === "/admin/bindings") return jsonResponse({ revision: 1, bindings: {} });
    if (path === "/admin/oauth/accounts") return jsonResponse(OAUTH_ACCOUNTS);
    if (path === "/admin/quota") return jsonResponse(QUOTA);
    if (path === "/admin/cloud/presets") return jsonResponse({ presets: [{ id: "synth-a", display_name: "A 预设" }, { id: "synth-b", display_name: "B 预设" }] });
    if (path === "/admin/cloud/provider-test") return jsonResponse({ ok: true, key_set: true, results: [{ status: "ok", pass: true, message: "连通正常" }] });
    if (path === "/admin/cloud/provider-models") return jsonResponse({ ok: true });
    if (path === "/admin/cloud/provider-update") {
      return jsonResponse(updateStatus === 409
        ? { error: "config_conflict" }
        : { ok: true });
    }
    if (path === "/admin/oauth/login") return jsonResponse({ flow_id: "f", user_code: "X", verification_uri: "u", status: "pending" });
    return jsonResponse({}, 404);
  }));
  return { posts, bumpGets: () => { gets = Math.max(gets, 1); } };
}

describe("S7i-1 凭据轮转如实回执", () => {
  it("保存 key → payload 带 key_action:replace；托管 key 错误如实浮出且不清输入；成功才清", async () => {
    const posts: { path: string; body: unknown }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      const method = init?.method ?? "GET";
      if (method === "POST") posts.push({ path, body: init?.body ? JSON.parse(String(init.body)) : null });
      if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
      if (path === "/admin/cloud/providers") return jsonResponse(PROVIDERS);
      if (path === "/admin/profiles") return jsonResponse(PROFILES);
      if (path === "/admin/bindings") return jsonResponse({ revision: 1, bindings: {} });
      if (path === "/admin/oauth/accounts") return jsonResponse(OAUTH_ACCOUNTS);
      if (path === "/admin/quota") return jsonResponse(QUOTA);
      if (path === "/admin/cloud/provider-update") {
        const body = JSON.parse(String(init?.body)) as { api_key?: string };
        if (body.api_key === "sk-bad") {
          return jsonResponse({ error: "external_key_managed", detail: "key 由外部托管，请经 env 轮转" }, 400);
        }
        return jsonResponse({ ok: true });
      }
      return jsonResponse({}, 404);
    }));
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-detail-prov-a");
    // 失败形态：key 输入 → 保存 → 错误浮出 + 输入保留
    await user.type(screen.getByTestId("cloud-api-key-prov-a"), "sk-bad");
    await user.click(screen.getByTestId("cloud-save-prov-a"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/provider-update"
      && (p.body as Record<string, unknown>).key_action === "replace")).toBe(true));  // RED：缺 key_action
    expect(await screen.findByTestId("cloud-save-note-prov-a")).toHaveTextContent("外部托管");
    expect((screen.getByTestId("cloud-api-key-prov-a") as HTMLInputElement).value).toBe("sk-bad");  // 不清输入
    // 成功形态：输入清空 + 已保存
    fireEvent.change(screen.getByTestId("cloud-api-key-prov-a"), { target: { value: "sk-good" } });
    await user.click(screen.getByTestId("cloud-save-prov-a"));
    await waitFor(() => expect(screen.getByTestId("cloud-save-note-prov-a").textContent).toContain("已保存"));
    expect((screen.getByTestId("cloud-api-key-prov-a") as HTMLInputElement).value).toBe("");
    // 无 key 编辑（清空后原样保存）→ payload 不带 key_action
    await user.click(screen.getByTestId("cloud-save-prov-a"));
    await waitFor(() => {
      const updates = posts.filter((p) => p.path === "/admin/cloud/provider-update");
      const last = updates[updates.length - 1];
      expect(last && (last.body as Record<string, unknown>).key_action).toBeUndefined();
    });
  });
});

describe("S7i-2 预设凭据独立态", () => {
  it("A 输入 key → 切 B → B 输入为空；A 提交成功后 A 清空", async () => {
    const posts: { path: string; body: unknown }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      const method = init?.method ?? "GET";
      if (method === "POST" && path === "/admin/cloud/providers") posts.push({ path, body: JSON.parse(String(init?.body)) });
      if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
      if (path === "/admin/cloud/providers") return jsonResponse(PROVIDERS);
      if (path === "/admin/profiles") return jsonResponse(PROFILES);
      if (path === "/admin/bindings") return jsonResponse({ revision: 1, bindings: {} });
      if (path === "/admin/oauth/accounts") return jsonResponse(OAUTH_ACCOUNTS);
      if (path === "/admin/quota") return jsonResponse(QUOTA);
      if (path === "/admin/cloud/presets") return jsonResponse({ presets: [{ id: "synth-a", display_name: "A 预设" }, { id: "synth-b", display_name: "B 预设" }] });
      return jsonResponse({}, 404);
    }));
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("cloud-list");
    await user.click(screen.getByTestId("cloud-add-source"));
    await screen.findByTestId("cloud-add-drawer");
    // RED：单一共享输入态 → A 的 key 泄入 B
    await user.type(screen.getByTestId("cloud-add-preset-key-synth-a"), "sk-a");
    expect((screen.getByTestId("cloud-add-preset-key-synth-b") as HTMLInputElement).value).toBe("");
    await user.click(screen.getByTestId("cloud-add-preset-apply-synth-a"));
    await waitFor(() => expect(posts.length).toBe(1));
    expect((posts[0].body as Record<string, unknown>).preset).toBe("synth-a");
    await waitFor(() => expect((screen.getByTestId("cloud-add-preset-key-synth-a") as HTMLInputElement).value).toBe(""));  // 成功清空
  });
});

describe("S7i-3 草稿 CAS（fingerprint 锚定 + dirty 追踪）", () => {
  it("提交体带草稿期 fingerprint 且仅含 dirty 字段；冲突 → 编辑保留 + 开关回滚服务端态", async () => {
    const { posts } = stubTwoRound("fp-1", "fp-9");
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("cloud-list");
    await waitFor(() => expect(screen.getByTestId("cloud-item-prov-a")).toBeInTheDocument());
    await user.click(screen.getByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-detail-prov-a");
    // enabled 翻转（dirty）→ 提交
    await user.click(screen.getByTestId("cloud-enabled-prov-a"));
    await waitFor(() => expect(posts.filter((p) => p.path === "/admin/cloud/provider-update").length).toBe(1));
    const body = posts.filter((p) => p.path === "/admin/cloud/provider-update")[0].body as Record<string, unknown>;
    expect(body.expected_config_fingerprint).toBe("fp-1");   // RED：草稿期锚定
    expect(body.enabled).toBe(false);
    expect(body.openai_base).toBeUndefined();                // 仅 dirty 字段
    // 409 → 开关回滚服务端确认态（enabled 回 true）+ 编辑保留
    await waitFor(() => expect((screen.getByTestId("cloud-enabled-prov-a") as HTMLInputElement).checked).toBe(true));
    expect(screen.getByTestId("cloud-save-note-prov-a")).toHaveTextContent("冲突");
  });
});

describe("S7i-4 探测结果过期绑定", () => {
  it("探测后配置推进（fingerprint 变更）→ 旧结果不再显示", async () => {
    const { bumpGets } = stubTwoRound("fp-1", "fp-9", 200);
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("cloud-list");
    await waitFor(() => expect(screen.getByTestId("cloud-item-prov-a")).toBeInTheDocument());
    await user.click(screen.getByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-detail-prov-a");
    await user.click(screen.getByTestId("cloud-probe-prov-a"));
    expect(await screen.findByTestId("cloud-probe-result-prov-a")).toHaveTextContent("连通正常");
    // 配置推进（fingerprint 变更）→ 旧结果丢弃
    bumpGets();
    await user.click(screen.getByTestId("cloud-model-discover-prov-a"));  // 触发 providers 重取
    await waitFor(() => expect(screen.queryByTestId("cloud-probe-result-prov-a")).toBeNull());  // RED：旧结果残留
  });
});

describe("S7i-5 spec 模型开关无效面（核出语义）", () => {
  it("声明面模型（model_specs 键）恒可路由 → 锁定呈现不给无效控件；user-added 模型才有效勾选", async () => {
    const posts: { path: string; body: unknown }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      const method = init?.method ?? "GET";
      if (method === "POST") posts.push({ path, body: init?.body ? JSON.parse(String(init.body)) : null });
      if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
      if (path === "/admin/cloud/providers") {
        // m-user：仅 enabled_models（无 spec）→ disable 有效；
        // m1/m2/m3 ∈ model_specs → floor_models 并集恒可路由（disable 无效面）
        return jsonResponse({ ...PROVIDERS, providers: [{
          ...PROVIDERS.providers[0],
          enabled_models: ["m1", "m2", "m-user"],
          model_specs: [{ id: "m1" }, { id: "m2" }, { id: "m3" }],
        }] });
      }
      if (path === "/admin/profiles") return jsonResponse(PROFILES);
      if (path === "/admin/bindings") return jsonResponse({ revision: 1, bindings: {} });
      if (path === "/admin/oauth/accounts") return jsonResponse(OAUTH_ACCOUNTS);
      if (path === "/admin/quota") return jsonResponse(QUOTA);
      if (path === "/admin/cloud/provider-models") return jsonResponse({ ok: true });
      return jsonResponse({}, 404);
    }));
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-models-prov-a");
    // 声明面：锁定徽标 + 无勾选控件（RED：现状给无效 checkbox）
    for (const m of ["m1", "m2", "m3"]) {
      expect(screen.getByTestId(`cloud-model-locked-prov-a-${m}`)).toBeInTheDocument();
      expect(screen.queryByTestId(`cloud-model-check-prov-a-${m}`)).toBeNull();
    }
    // user-added：有效勾选 → disable 动作
    const chk = screen.getByTestId("cloud-model-check-prov-a-m-user") as HTMLInputElement;
    expect(chk.checked).toBe(true);
    await user.click(chk);
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/provider-models"
      && (p.body as Record<string, unknown>).action === "disable"
      && (p.body as Record<string, unknown>).model === "m-user")).toBe(true));
  });
});
