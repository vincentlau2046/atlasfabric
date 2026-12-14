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

  it("块13 #1：保存体永不携带 enabled（单写口——开关为唯一写口）", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubAll(posts);
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-detail-prov-a");
    // 开关翻转（立即路径——合法 enabled 写口，cas=latest）
    await user.click(screen.getByTestId("cloud-enabled-prov-a"));
    await waitFor(() => expect(posts.some((p) => (p.body as Record<string, unknown>).enabled === false)).toBe(true));
    // 编辑 base 后保存——保存体禁带 enabled（开关翻转后的草稿镜像不得骑
    // 重锚 fp 覆盖服务端 enabled 态：O5 已知限制①双写口收敛）
    await user.type(screen.getByTestId("cloud-openai-base-prov-a"), "9");
    await user.click(screen.getByTestId("cloud-save-prov-a"));
    await waitFor(() => expect(posts.filter((p) => p.path === "/admin/cloud/provider-update").length).toBeGreaterThanOrEqual(2));
    const savePost = posts.filter((p) => p.path === "/admin/cloud/provider-update").at(-1)!;
    expect((savePost.body as Record<string, unknown>).openai_base).toBeDefined();
    expect((savePost.body as Record<string, unknown>).enabled).toBeUndefined();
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

describe("Q03 T4b：anthropic_auth 编辑面（#21 契约① console 最小面）", () => {
  it("scheme 下拉渲染（缺省 x-api-key）+ 置 bearer 保存体携带；未触碰不携带", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubAll(posts);
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-detail-prov-a");
    // 缺省显式 x-api-key（网关投影归一）
    const sel = screen.getByTestId("cloud-anthropic-auth-prov-a") as HTMLSelectElement;
    expect(sel.value).toBe("x-api-key");
    // 未触碰 → 保存体不带 anthropic_auth（dirty-only 提交契约）
    await user.type(screen.getByTestId("cloud-openai-base-prov-a"), "9");
    await user.click(screen.getByTestId("cloud-save-prov-a"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/provider-update")).toBe(true));
    expect(posts.some((p) => (p.body as Record<string, unknown>).anthropic_auth !== undefined)).toBe(false);
    // 置 bearer → 保存体携带 anthropic_auth
    await user.selectOptions(sel, "bearer");
    await user.click(screen.getByTestId("cloud-save-prov-a"));
    await waitFor(() => expect(posts.some((p) =>
      (p.body as Record<string, unknown>).anthropic_auth === "bearer")).toBe(true));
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

/* ── S7j（安全评审十一批，终态批）：凭据代际与开关态收口 ── */

describe("S7j-1 失效端点显式清除", () => {
  it("清空 anthropic_base 保存 → 提交体带显式 null（网关侧契约：被移除端点零请求零凭据替换）", async () => {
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
      if (path === "/admin/cloud/provider-update") return jsonResponse({ ok: true });
      return jsonResponse({}, 404);
    }));
    const user = userEvent.setup();
    renderBench();
    await waitFor(() => expect(screen.getByTestId("cloud-item-prov-a")).toBeInTheDocument());
    await user.click(screen.getByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-detail-prov-a");
    // 第一步：清空 anthropic_base（服务端原值 https://a.example/anthropic）→ 保存
    fireEvent.change(screen.getByTestId("cloud-anthropic-base-prov-a"), { target: { value: "" } });
    await user.click(screen.getByTestId("cloud-save-prov-a"));
    await waitFor(() => expect(posts.length).toBe(1));
    // RED：现状把「显式清除」当「未触碰」处理（不带键）
    const body = posts[0].body as Record<string, unknown>;
    expect(body).toHaveProperty("anthropic_base", null);   // 显式 null（非缺省）
    expect(body).not.toHaveProperty("openai_base");        // 未触碰字段仍缺省
    // 网关侧契约（测试注释钉住）：provider-update 收到显式 null 即摘除该端点，
    // 最终端点集在探测/使用前重算——被移除端点零请求、零凭据替换（server 侧
    // _handle_cloud_provider_update 语义；console 线契约 = 显式 null 形）。
  });
});

describe("S7j-2 凭据轮转代际 CAS（以 fp 代代际）", () => {
  it("并发轮转 409 → 编辑保留 + 重锚后重试以新 fp 成功", async () => {
    // 代际事实链：网关无独立凭据 generation 字段——轮转即配置写 →
    // config_fingerprint 变更，fp 已覆盖代际（ledger 注明「以 fp 代代际」）。
    let gets = 0;
    const posts: { path: string; body: unknown }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      const method = init?.method ?? "GET";
      const fp = gets === 0 ? "fp-1" : "fp-9";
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
      if (path === "/admin/cloud/provider-update") {
        const body = JSON.parse(String(init?.body)) as { expected_config_fingerprint?: string };
        return jsonResponse(body.expected_config_fingerprint === "fp-1"
          ? { error: "config_conflict" }
          : { ok: true });
      }
      return jsonResponse({}, 404);
    }));
    const user = userEvent.setup();
    renderBench();
    await waitFor(() => expect(screen.getByTestId("cloud-item-prov-a")).toBeInTheDocument());
    await user.click(screen.getByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-detail-prov-a");
    // 编辑 → 首次提交（草稿期 fp-1）→ 409（并发轮转到 fp-9）
    fireEvent.change(screen.getByTestId("cloud-openai-base-prov-a"), { target: { value: "https://a.example/v2" } });
    await user.click(screen.getByTestId("cloud-save-prov-a"));
    await waitFor(() => expect(posts.filter((p) => p.path === "/admin/cloud/provider-update").length).toBe(1));
    expect(screen.getByTestId("cloud-save-note-prov-a").textContent).toContain("冲突");
    // 重试（合并后重锚）→ 新 fp → 200
    await user.click(screen.getByTestId("cloud-save-prov-a"));
    await waitFor(() => expect(posts.filter((p) => p.path === "/admin/cloud/provider-update").length).toBe(2));
    const second = posts.filter((p) => p.path === "/admin/cloud/provider-update")[1].body as Record<string, unknown>;
    expect(second.expected_config_fingerprint).toBe("fp-9");   // RED：重锚后新代际
    await waitFor(() => expect(screen.getByTestId("cloud-save-note-prov-a").textContent).toContain("已保存"));
    // 编辑跨 409 保留（未静默丢弃）
    expect((screen.getByTestId("cloud-openai-base-prov-a") as HTMLInputElement).value).toBe("https://a.example/v2");
  });
});

describe("S7j-3 探测结果代际回传", () => {
  it("探测后凭据/配置轮转成功 → 既有结果失效不显示", async () => {
    let gets = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      const fp = gets === 0 ? "fp-1" : "fp-2";
      if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
      if (path === "/admin/cloud/providers") {
        gets += 1;
        return jsonResponse({ ...PROVIDERS, providers: [{ ...PROVIDERS.providers[0], config_fingerprint: fp }] });
      }
      if (path === "/admin/profiles") return jsonResponse(PROFILES);
      if (path === "/admin/bindings") return jsonResponse({ revision: 1, bindings: {} });
      if (path === "/admin/oauth/accounts") return jsonResponse(OAUTH_ACCOUNTS);
      if (path === "/admin/quota") return jsonResponse(QUOTA);
      if (path === "/admin/cloud/provider-test") return jsonResponse({ ok: true, key_set: true, results: [{ status: "ok", pass: true, message: "连通正常" }] });
      if (path === "/admin/cloud/provider-update") return jsonResponse({ ok: true });   // 轮转成功
      return jsonResponse({}, 404);
    }));
    const user = userEvent.setup();
    renderBench();
    await waitFor(() => expect(screen.getByTestId("cloud-item-prov-a")).toBeInTheDocument());
    await user.click(screen.getByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-detail-prov-a");
    await user.click(screen.getByTestId("cloud-probe-prov-a"));
    expect(await screen.findByTestId("cloud-probe-result-prov-a")).toHaveTextContent("连通正常");
    // 轮转成功（fp 推进 fp-1→fp-2）→ 旧结果失效
    fireEvent.change(screen.getByTestId("cloud-api-key-prov-a"), { target: { value: "sk-new" } });
    await user.click(screen.getByTestId("cloud-save-prov-a"));
    await waitFor(() => expect(screen.queryByTestId("cloud-probe-result-prov-a")).toBeNull());  // RED：旧结果残留
  });
});

describe("S7j-4 enable 开关脱离 pinned draft", () => {
  it("未保存 URL 编辑在场时切开关 → 提交用最新确认 fp，URL 编辑保留不丢", async () => {
    let gets = 0;
    const posts: { path: string; body: unknown }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      const method = init?.method ?? "GET";
      const fp = gets === 0 ? "fp-1" : "fp-9";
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
      if (path === "/admin/cloud/provider-update") return jsonResponse({ ok: true });
      return jsonResponse({}, 404);
    }));
    const user = userEvent.setup();
    renderBench();
    await waitFor(() => expect(screen.getByTestId("cloud-item-prov-a")).toBeInTheDocument());
    await user.click(screen.getByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-detail-prov-a");
    // 草稿未保存 URL 编辑
    fireEvent.change(screen.getByTestId("cloud-openai-base-prov-a"), { target: { value: "https://a.example/v9" } });
    // 服务端状态被他端推进（fp-1→fp-9）；本端刷新视图（草稿编辑保留）
    await user.click(screen.getByTestId("cloud-model-discover-prov-a"));
    await waitFor(() => expect(posts.length).toBe(0));  // 刷新为 GET（无 POST）
    // 切开关（立即动作）→ 提交体用最新确认态 fp-9（独立于草稿 fp-1）
    await user.click(screen.getByTestId("cloud-enabled-prov-a"));
    await waitFor(() => expect(posts.filter((p) => p.path === "/admin/cloud/provider-update").length).toBe(1));
    const body = posts[0].body as Record<string, unknown>;
    expect(body.expected_config_fingerprint).toBe("fp-9");   // RED：脱离 pinned draft
    expect(body.enabled).toBe(false);
    expect(body.openai_base).toBeUndefined();                // 开关不夹带草稿编辑
    // 未保存 URL 编辑保留（不静默 rebase/丢弃）
    expect((screen.getByTestId("cloud-openai-base-prov-a") as HTMLInputElement).value).toBe("https://a.example/v9");
  });
});


describe("0.1.29 F10 逐协议分级", () => {
  function stubF10(providerTestBody: unknown) {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      const method = init?.method ?? "GET";
      if (path === "/admin/cloud/providers" && method === "GET") {
        return jsonResponse({ providers: [{ name: "prov-a", enabled: true,
          openai_base: "http://stub/v1", api_key_set: true, enabled_models: ["m1"],
          config_fingerprint: "fp1" }] });
      }
      if (path === "/admin/cloud/provider-test" && method === "POST") return jsonResponse(providerTestBody);
      if (path === "/api/quota") return jsonResponse({ providers: {} });
      if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
      return jsonResponse({}, 404);
    }));
  }

  it("双协议一成一败=部分可用（逐协议 grade 行内呈现）", async () => {
    stubF10({ ok: false, key_set: true, overall: "partial", results: [
      { status: "ok", pass: true, base: "openai", grade: "available", message: "探测通过" },
      { status: "rate_limited", pass: true, base: "anthropic", grade: "limited", message: "限流（key 有效性的旁证）" },
    ] });
    const user = userEvent.setup();
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><CloudWorkbench /></QueryClientProvider>);
    await user.click(await screen.findByTestId("cloud-probe-prov-a"));
    const out = await screen.findByTestId("cloud-probe-result-prov-a");
    expect(out.textContent).toContain("openai：可用");
    expect(out.textContent).toContain("anthropic：限流");
    expect(out.textContent).toContain("部分可用");
  });

  it("429=限流非正常（grade=limited 不得呈现为整体可用）", async () => {
    stubF10({ ok: true, key_set: true, overall: "limited", results: [
      { status: "rate_limited", pass: true, base: "openai", grade: "limited", message: "限流" },
    ] });
    const user = userEvent.setup();
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><CloudWorkbench /></QueryClientProvider>);
    await user.click(await screen.findByTestId("cloud-probe-prov-a"));
    const out = await screen.findByTestId("cloud-probe-result-prov-a");
    expect(out.textContent).toContain("限流");
    expect(out.textContent).toContain("非正常");
    expect(out.textContent).not.toContain("连通正常");
  });
});
