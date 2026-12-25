/* S7-④ 云端接入工作台（O5 设计 §3.4）：Master-Detail（cloud 厂商 + O4 OAuth
 * 账号池 + profiles/bindings 兼容项）+ 预设快添抽屉 + 启用/探测/保存 +
 * api_key|oauth 双凭据表单 + 可路由模型勾选网格（拉取/手输/短别名）。 */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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

function stubAll(posts?: { path: string; body: unknown }[], _puts?: unknown[],
                 opts?: { aliasStatus?: number }) {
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
    if (path === "/admin/quota/refresh") return jsonResponse({ ok: true });
    if (path === "/admin/cloud/presets") {
      return jsonResponse({ presets: [{ id: "synth-a", display_name: "Provider A（合成示例）", openai_base: "https://a.example/v1", model_count: 3 }] });
    }
    if (path === "/admin/cloud/provider-test") {
      return jsonResponse({ ok: true, key_set: true, results: [{ status: "ok", pass: true, message: "连通正常" }] });
    }
    if (path === "/admin/cloud/provider-models") return jsonResponse({ ok: true });
    if (path === "/admin/cloud/discover") return jsonResponse({ status: "ok", cloud_models: 0, models: [] });
    if (path === "/admin/cloud/provider-update") return jsonResponse({ ok: true });
    if (path === "/admin/cloud/provider-alias") {
      // 客户端把 409 映射为 {kind:"conflict"}（api/cloud.ts）——stub 以状态码驱动
      return jsonResponse({ error: "config_conflict" }, opts?.aliasStatus ?? 200);
    }
    if (path === "/admin/oauth/login" && method === "POST") {
      return jsonResponse({ flow_id: "flow-1", user_code: "ABCD-1234", verification_uri: "https://example.dev", status: "pending" });
    }
    if (path.startsWith("/admin/oauth/") && method === "DELETE") return jsonResponse({ ok: true });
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
    // 可路由模型网格：声明面解锁勾选（Q09 #3 改判语义）+ 短别名 short-1
    const grid = screen.getByTestId("cloud-models-prov-a");
    expect(grid.textContent).toContain("short-1");
    expect(grid.textContent).toContain("声明面");
    const m1chk = screen.getByTestId("cloud-model-check-prov-a-m1") as HTMLInputElement;
    expect(m1chk.checked).toBe(true);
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
    // v0.1.40 两步式：第一步选形态（不出凭据输入）
    expect(within(drawer).getByText("第一步：选择接入形态")).toBeInTheDocument();
    expect(within(drawer).queryByTestId("cloud-add-preset-key-synth-a")).toBeNull();
    await user.click(within(drawer).getByTestId("cloud-add-pick-synth-a"));
    // 第二步：该预设的凭据表单
    expect(within(drawer).getByText("第二步：凭据（Provider A（合成示例））")).toBeInTheDocument();
    await user.type(screen.getByTestId("cloud-add-preset-key-synth-a"), "sk-preset");
    await user.click(screen.getByTestId("cloud-add-preset-apply-synth-a"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/providers"
      && (p.body as Record<string, unknown>).preset === "synth-a")).toBe(true));
    // 返回重选 → 手填形态
    await user.click(screen.getByTestId("cloud-add-back"));
    await user.click(screen.getByTestId("cloud-add-pick-manual"));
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
    if (path === "/admin/cloud/discover") return jsonResponse({ status: "ok", cloud_models: 0, models: [] });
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
    // v0.1.40 两步式下凭据独立态 = per-预设键控跨导航保留：A 输入 → 返回 →
    // 选 B → B 输入为空 → 返回 → A 输入仍保留（单一共享态会泄入/清丢）。
    await user.click(screen.getByTestId("cloud-add-pick-synth-a"));
    await user.type(screen.getByTestId("cloud-add-preset-key-synth-a"), "sk-a");
    await user.click(screen.getByTestId("cloud-add-back"));
    await user.click(screen.getByTestId("cloud-add-pick-synth-b"));
    expect((screen.getByTestId("cloud-add-preset-key-synth-b") as HTMLInputElement).value).toBe("");
    await user.click(screen.getByTestId("cloud-add-back"));
    await user.click(screen.getByTestId("cloud-add-pick-synth-a"));
    expect((screen.getByTestId("cloud-add-preset-key-synth-a") as HTMLInputElement).value).toBe("sk-a");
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
    await user.click(screen.getByTestId("cloud-model-discover-prov-a"));  // 真实发现成功 → providers 重取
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

describe("Q09 #3 spec 模型解锁勾选（disabled_models 面）", () => {
  it("声明面模型勾选=地板可达：停用→disable 写口+徽章保留；再勾→enable；user-added 同面", async () => {
    const posts: { path: string; body: unknown }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      const method = init?.method ?? "GET";
      if (method === "POST") posts.push({ path, body: init?.body ? JSON.parse(String(init.body)) : null });
      if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
      if (path === "/admin/cloud/providers") {
        // m-user：仅 enabled_models（无 spec，user-added 面）；
        // m1/m2/m3 ∈ model_specs（声明面，勾选=!disabled_models——地板可达）
        return jsonResponse({ ...PROVIDERS, providers: [{
          ...PROVIDERS.providers[0],
          enabled_models: ["m1", "m2", "m-user"],
          model_specs: [{ id: "m1" }, { id: "m2" }, { id: "m3" }],
          disabled_models: disabled.slice(),
        }] });
      }
      if (path === "/admin/profiles") return jsonResponse(PROFILES);
      if (path === "/admin/bindings") return jsonResponse({ revision: 1, bindings: {} });
      if (path === "/admin/oauth/accounts") return jsonResponse(OAUTH_ACCOUNTS);
      if (path === "/admin/quota") return jsonResponse(QUOTA);
      if (path === "/admin/cloud/provider-models" && method === "POST") {
        const b = init?.body ? JSON.parse(String(init.body)) : {};
        // 网关同型：POST 即改态（disable 写 disabled_models，enable 移出）
        if (b.action === "disable" && b.model === "m1") disabled = ["m1"];
        if (b.action === "enable" && b.model === "m1") disabled = [];
        return jsonResponse({ ok: true });
      }
      return jsonResponse({}, 404);
    }));
    let disabled: string[] = [];
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-models-prov-a");
    // 声明面：勾选在场且 checked（spec 键恒在声明并集，未停用=地板可达）
    for (const m of ["m1", "m2", "m3"]) {
      const c = screen.getByTestId(`cloud-model-check-prov-a-${m}`) as HTMLInputElement;
      expect(c.checked).toBe(true);
    }
    // 声明面停用：勾掉 m1 → disable 写口；刷新后 disabled_models 投影回显
    await user.click(screen.getByTestId("cloud-model-check-prov-a-m1"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/provider-models"
      && (p.body as Record<string, unknown>).action === "disable"
      && (p.body as Record<string, unknown>).model === "m1")).toBe(true));
    disabled = ["m1"];
    await waitFor(() => {
      const c = screen.getByTestId("cloud-model-check-prov-a-m1") as HTMLInputElement;
      return expect(c.checked).toBe(false);
    });
    expect(screen.getByTestId("cloud-models-prov-a").textContent).toContain("m1");  // 声明保留
    // 再勾 → enable 写口（网关侧移出 disabled_models + enabled_models 加回）
    await user.click(screen.getByTestId("cloud-model-check-prov-a-m1"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/provider-models"
      && (p.body as Record<string, unknown>).action === "enable"
      && (p.body as Record<string, unknown>).model === "m1")).toBe(true));
    // user-added 同面：disable 动作（网关侧维持现状仅移出 enabled_models）
    const chk = screen.getByTestId("cloud-model-check-prov-a-m-user") as HTMLInputElement;
    expect(chk.checked).toBe(true);
    await user.click(chk);
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/provider-models"
      && (p.body as Record<string, unknown>).action === "disable"
      && (p.body as Record<string, unknown>).model === "m-user")).toBe(true));
  });
});

describe("T0 高优回归修复（0.1.44 工单 39cc）", () => {
  it("T0-1：点「设置别名」绝不触发 provider-models POST（label 误触回归）", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubAll(posts);
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-models-prov-a");
    // 别名编辑按钮在 label 外——点击只进入编辑态，零模型勾选副作用
    await user.click(screen.getByTestId("cloud-alias-edit-prov-a-m1"));
    expect(screen.getByTestId("cloud-alias-input-prov-a-m1")).toBeInTheDocument();
    expect(posts.filter((p) => p.path === "/admin/cloud/provider-models")).toEqual([]);
  });

  it("T0-2：「刷新远端目录」真实发起 discover；仅 candidates 的未勾选模型渲染为未勾选复选框", async () => {
    const posts: { path: string; body: unknown }[] = [];
    let discovered = false;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      const method = init?.method ?? "GET";
      if (method === "POST") posts.push({ path, body: init?.body ? JSON.parse(String(init.body)) : null });
      if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
      if (path === "/admin/cloud/providers" && method === "GET") {
        // 发现完成前无候选；发现后 providers 带 candidates → refetch 渲染
        return jsonResponse({ ...PROVIDERS, providers: [{
          ...PROVIDERS.providers[0],
          candidates: discovered ? ["cand-9"] : [],
        }] });
      }
      if (path === "/admin/cloud/discover" && method === "POST") {
        discovered = true;
        return jsonResponse({ status: "ok", cloud_models: 1,
          models: [{ id: "cand-9", provider: "prov-a" }] });
      }
      if (path === "/admin/profiles") return jsonResponse(PROFILES);
      if (path === "/admin/bindings") return jsonResponse({ revision: 1, bindings: {} });
      if (path === "/admin/oauth/accounts") return jsonResponse(OAUTH_ACCOUNTS);
      if (path === "/admin/quota") return jsonResponse(QUOTA);
      return jsonResponse({}, 404);
    }));
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-models-prov-a");
    expect(screen.queryByTestId("cloud-model-check-prov-a-cand-9")).toBeNull();
    await user.click(screen.getByTestId("cloud-model-discover-prov-a"));
    await waitFor(() => expect(posts.some((p) =>
      p.path === "/admin/cloud/discover"
      && (p.body as Record<string, unknown>).provider === "prov-a")).toBe(true));
    // 结果提示 + 候选模型入场（未勾选——仅存在于 candidates）
    expect(await screen.findByTestId("cloud-discover-note-prov-a")).toHaveTextContent("已发现 1 个远端模型");
    const cand = await screen.findByTestId("cloud-model-check-prov-a-cand-9") as HTMLInputElement;
    expect(cand.checked).toBe(false);
    await user.click(cand);
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/provider-models"
      && (p.body as Record<string, unknown>).action === "enable"
      && (p.body as Record<string, unknown>).model === "cand-9")).toBe(true));
  });

  it("T0-3：VL 打标控件——点击发起 action:tag 且携带 supports_vision（三态循环）", async () => {
    const posts: { path: string; body: unknown }[] = [];
    let vl: boolean | null | undefined = undefined;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      const method = init?.method ?? "GET";
      if (method === "POST") posts.push({ path, body: init?.body ? JSON.parse(String(init.body)) : null });
      if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
      if (path === "/admin/cloud/providers" && method === "GET") {
        return jsonResponse({ ...PROVIDERS, providers: [{
          ...PROVIDERS.providers[0],
          model_specs: [{ id: "m1", ...(vl !== undefined ? { supports_vision: vl } : {}) }, { id: "m2" }, { id: "m3" }],
        }] });
      }
      if (path === "/admin/cloud/provider-models" && method === "POST") {
        const b = init?.body ? JSON.parse(String(init.body)) : {};
        if (b.action === "tag") vl = b.supports_vision;
        return jsonResponse({ ok: true });
      }
      if (path === "/admin/profiles") return jsonResponse(PROFILES);
      if (path === "/admin/bindings") return jsonResponse({ revision: 1, bindings: {} });
      if (path === "/admin/oauth/accounts") return jsonResponse(OAUTH_ACCOUNTS);
      if (path === "/admin/quota") return jsonResponse(QUOTA);
      return jsonResponse({}, 404);
    }));
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("cloud-item-prov-a"));
    const grid = await screen.findByTestId("cloud-models-prov-a");
    // 未声明 → VL 未标；点击 1 → tag supports_vision:true → VL 已支持
    expect(screen.getByTestId("cloud-model-vl-prov-a-m1")).toHaveTextContent("VL 未标");
    await user.click(screen.getByTestId("cloud-model-vl-prov-a-m1"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/provider-models"
      && (p.body as Record<string, unknown>).action === "tag"
      && (p.body as Record<string, unknown>).model === "m1"
      && (p.body as Record<string, unknown>).supports_vision === true)).toBe(true));
    expect(await screen.findByTestId("cloud-model-vl-prov-a-m1")).toHaveTextContent("VL 已支持");
    // 点击 2 → tag supports_vision:false → 纯文本
    await user.click(screen.getByTestId("cloud-model-vl-prov-a-m1"));
    await waitFor(() => expect(posts.filter((p) => p.path === "/admin/cloud/provider-models"
      && (p.body as Record<string, unknown>).action === "tag").length).toBe(2));
    expect(await screen.findByTestId("cloud-model-vl-prov-a-m1")).toHaveTextContent("纯文本");
    // 点击 3 → 清除（supports_vision:null）
    await user.click(screen.getByTestId("cloud-model-vl-prov-a-m1"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/provider-models"
      && (p.body as Record<string, unknown>).action === "tag"
      && (p.body as Record<string, unknown>).supports_vision === null)).toBe(true));
    expect(grid.textContent).toContain("m1");  // 打标不改勾选能力（T4 兼容）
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
      if (path === "/admin/cloud/discover") return jsonResponse({ status: "ok", cloud_models: 0, models: [] });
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
    // A5 修订：冲突未处置期间保存禁用；重锚=用户动作（按钮）→ 新 fp
    expect(screen.getByTestId("cloud-save-prov-a")).toBeDisabled();
    await user.click(screen.getByTestId("cloud-conflict-reanchor-prov-a"));
    await waitFor(() => expect(screen.getByTestId("cloud-save-prov-a")).not.toBeDisabled());
    // 重试（重锚后）→ 新 fp → 200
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
      if (path === "/admin/cloud/discover") return jsonResponse({ status: "ok", cloud_models: 0, models: [] });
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
    // T0-2 改判：刷新远端目录 = 真实发现 POST（旧钉「零 POST」即回归本体）
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/discover")).toBe(true));
    // 切开关（立即动作）→ 提交体用最新确认态 fp-9（独立于草稿 fp-1）
    await user.click(screen.getByTestId("cloud-enabled-prov-a"));
    await waitFor(() => expect(posts.filter((p) => p.path === "/admin/cloud/provider-update").length).toBe(1));
    const body = posts.filter((p) => p.path === "/admin/cloud/provider-update")[0].body as Record<string, unknown>;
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

/* ── v0.1.40（用户工作单）：OAuth 轮询闭环 / 两击式解绑与删源 / 别名行内
 *    编辑 / 配额结构化摘要与手动刷新 ── */

/** v0.1.40 轮询测试专用 stub：POST login 固定 flow-1，GET 轮询响应由 pollFn
 * 脚本化驱动；记录 POST。 */
function stubFlow(poll: (n: number) => Response) {
  const posts: { path: string; body: unknown }[] = [];
  let pollCalls = 0;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
    const path = url.pathname;
    const method = init?.method ?? "GET";
    if (method === "POST" || method === "DELETE") {
      posts.push({ path, body: init?.body ? JSON.parse(String(init.body)) : null });
    }
    if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
    if (path === "/admin/cloud/providers") return jsonResponse(PROVIDERS);
    if (path === "/admin/profiles") return jsonResponse(PROFILES);
    if (path === "/admin/bindings") return jsonResponse({ revision: 1, bindings: {} });
    if (path === "/admin/oauth/accounts") return jsonResponse(OAUTH_ACCOUNTS);
    if (path === "/admin/quota") return jsonResponse(QUOTA);
    if (path === "/admin/oauth/login" && method === "POST") {
      return jsonResponse({ flow_id: "flow-1", user_code: "ABCD-1234", verification_uri: "https://example.dev", interval_s: 5 });
    }
    if (path === "/admin/oauth/login/flow-1") {
      pollCalls += 1;
      return poll(pollCalls);
    }
    return jsonResponse({}, 404);
  }));
  return { posts, count: () => pollCalls };
}

describe("v0.1.40 OAuth Device Flow 轮询状态机（P0）", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("pending 续轮询 → done 停表并刷新三查询；done 后不再轮询", async () => {
    const { count } = stubFlow((n) => jsonResponse(n >= 2 ? { status: "done" } : { status: "pending" }));
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBench();
    await user.click(await screen.findByTestId("cloud-oauth-codex"));
    await screen.findByTestId("cloud-oauth-detail-codex");
    await user.click(screen.getByTestId("cloud-oauth-bind-codex"));
    expect(await screen.findByTestId("cloud-oauth-flow")).toHaveTextContent("等待浏览器确认");
    // 第 1 拍（interval_s=5）pending → 续轮询
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(screen.getByTestId("cloud-oauth-flow-status")).toHaveTextContent("等待浏览器确认");
    expect(count()).toBe(1);
    // 第 2 拍 done → 停表 + 三查询失效重取
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(await screen.findByTestId("cloud-oauth-flow-status")).toHaveTextContent("授权完成");
    expect(count()).toBe(2);
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
    expect(count()).toBe(2);   // done 后定时器已清——不再轮询
  });

  it("连续 3 次 502 → 轮询暂停（不再排程）", async () => {
    const { count } = stubFlow(() => jsonResponse({}, 502));
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBench();
    await user.click(await screen.findByTestId("cloud-oauth-codex"));
    await screen.findByTestId("cloud-oauth-detail-codex");
    await user.click(screen.getByTestId("cloud-oauth-bind-codex"));
    expect(await screen.findByTestId("cloud-oauth-flow")).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(15000); });
    expect(screen.getByTestId("cloud-oauth-flow-status")).toHaveTextContent("轮询已暂停");
    expect(count()).toBe(3);
    await act(async () => { await vi.advanceTimersByTimeAsync(20000); });
    expect(count()).toBe(3);   // 暂停后不再排程
  });

  it("授权流 expired → 终止；404 → 终止（各自停表）", async () => {
    // expired
    {
      const { count } = stubFlow(() => jsonResponse({ status: "expired" }));
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      renderBench();
      await user.click(await screen.findByTestId("cloud-oauth-codex"));
      await user.click(screen.getByTestId("cloud-oauth-bind-codex"));
      await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
      expect(screen.getByTestId("cloud-oauth-flow-status")).toHaveTextContent("授权已过期");
      await act(async () => { await vi.advanceTimersByTimeAsync(20000); });
      expect(count()).toBe(1);
      vi.useRealTimers();
    }
    // 404
    {
      const { count } = stubFlow(() => jsonResponse({}, 404));
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      renderBench();
      await user.click(await screen.findByTestId("cloud-oauth-codex"));
      await user.click(screen.getByTestId("cloud-oauth-bind-codex"));
      await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
      expect(screen.getByTestId("cloud-oauth-flow-status")).toHaveTextContent("404");
      await act(async () => { await vi.advanceTimersByTimeAsync(20000); });
      expect(count()).toBe(1);
      vi.useRealTimers();
    }
  });
});

describe("v0.1.40 OAuth 解绑两击式 + 配额结构化摘要与手动刷新", () => {
  it("解绑：首击武装不出 DELETE，再击 DELETE /admin/oauth/<account_id>", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubAll(posts);
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("cloud-oauth-codex"));
    await screen.findByTestId("cloud-oauth-detail-codex");
    const btn = screen.getByTestId("cloud-oauth-unbind-codex-acc-1");
    await user.click(btn);
    expect(btn).toHaveTextContent("确认解绑？");
    expect(posts.filter((p) => p.path === "/admin/oauth/acc-1").length).toBe(0);
    await user.click(btn);
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/oauth/acc-1")).toBe(true));
    expect(await screen.findByTestId("cloud-oauth-detail-codex")).toHaveTextContent("已解绑");
  });

  it("配额摘要结构化：每账号窗口行 + 百分比条；不再整窗 JSON dump；刷新走 POST /admin/quota/refresh", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubAll(posts);
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("cloud-oauth-codex"));
    const q = await screen.findByTestId("cloud-oauth-quota-codex");
    expect(q.textContent).toContain("primary_used_percent");
    expect(q.textContent).toContain("42%");
    expect(q.textContent).toContain("secondary_used_percent");
    expect(q.textContent).toContain("10%");
    expect(q.textContent).not.toContain("窗口 {");   // 旧 JSON.stringify 整行 dump 已移除
    expect(screen.getByTestId("cloud-oauth-quota-acct-codex-acc-1")).toBeInTheDocument();
    await user.click(screen.getByTestId("cloud-oauth-quota-refresh-codex"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/quota/refresh")).toBe(true));
  });
});

describe("v0.1.40 接入源删除两击式 + 别名行内编辑", () => {
  it("删源：首击武装不出 DELETE，再击 DELETE /admin/cloud/providers {name}", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubAll(posts);
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-detail-prov-a");
    const btn = screen.getByTestId("cloud-delete-prov-a");
    await user.click(btn);
    expect(btn).toHaveTextContent("确认删除");
    expect(posts.filter((p) => p.path === "/admin/cloud/providers").length).toBe(0);
    await user.click(btn);
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/providers"
      && (p.body as Record<string, unknown>).name === "prov-a")).toBe(true));
  });

  it("别名行内编辑：预填现值 → 保存 POST provider-alias（最新指纹 CAS）", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubAll(posts);
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-detail-prov-a");
    await user.click(screen.getByTestId("cloud-alias-edit-prov-a-m1"));
    const input = screen.getByTestId("cloud-alias-input-prov-a-m1") as HTMLInputElement;
    expect(input.value).toBe("short-1");   // 预填现值
    await user.clear(input);
    await user.type(input, "s1");
    await user.click(screen.getByTestId("cloud-alias-save-prov-a-m1"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/cloud/provider-alias"
      && (p.body as Record<string, unknown>).alias === "s1"
      && (p.body as Record<string, unknown>).model_id === "m1"
      && (p.body as Record<string, unknown>).expected_config_fingerprint === "fp-1")).toBe(true));
  });

  it("别名 409 冲突 → 如实提示复核（编辑面保留）", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubAll(posts, undefined, { aliasStatus: 409 });
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-detail-prov-a");
    await user.click(screen.getByTestId("cloud-alias-edit-prov-a-m2"));
    await user.type(screen.getByTestId("cloud-alias-input-prov-a-m2"), "s2");
    await user.click(screen.getByTestId("cloud-alias-save-prov-a-m2"));
    await waitFor(() => expect(screen.getByTestId("cloud-save-note-prov-a"))
      .toHaveTextContent("配置冲突"));
    expect(posts.some((p) => p.path === "/admin/cloud/provider-alias")).toBe(true);
  });
});


describe("模型区状态过滤（0.1.49 前收口，工作单 39cc）", () => {
  it("计数 已启用 N/共 M 同源 + 全部/已启用/未启用 三态筛选（纯视图态，不触服务端）", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
      if (path === "/admin/cloud/providers") {
        // m1/m2 ∈ specs（m2 停用）；m-user 仅 enabled_models（user-added）→ 共 3，已启用 2
        return jsonResponse({ ...PROVIDERS, providers: [{
          ...PROVIDERS.providers[0],
          enabled_models: ["m1", "m-user"],
          model_specs: [{ id: "m1" }, { id: "m2" }],
          disabled_models: ["m2"],
        }] });
      }
      if (path === "/admin/profiles") return jsonResponse(PROFILES);
      if (path === "/admin/bindings") return jsonResponse({ revision: 1, bindings: {} });
      if (path === "/admin/oauth/accounts") return jsonResponse(OAUTH_ACCOUNTS);
      if (path === "/admin/quota") return jsonResponse(QUOTA);
      return jsonResponse({}, 404);
    }));
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("cloud-item-prov-a"));
    await screen.findByTestId("cloud-models-prov-a");
    expect(screen.getByTestId("cloud-model-count-prov-a")).toHaveTextContent("已启用 2 / 共 3");
    const grid = screen.getByTestId("cloud-models-prov-a");
    for (const m of ["m1", "m2", "m-user"]) {
      expect(within(grid).getByTestId(`cloud-model-check-prov-a-${m}`)).toBeInTheDocument();
    }
    await user.click(screen.getByTestId("cloud-model-filter-prov-a-disabled"));
    expect(within(grid).getByTestId("cloud-model-check-prov-a-m2")).toBeInTheDocument();
    expect(within(grid).queryByTestId("cloud-model-check-prov-a-m1")).toBeNull();
    expect(within(grid).queryByTestId("cloud-model-check-prov-a-m-user")).toBeNull();
    await user.click(screen.getByTestId("cloud-model-filter-prov-a-enabled"));
    expect(within(grid).getByTestId("cloud-model-check-prov-a-m1")).toBeInTheDocument();
    expect(within(grid).getByTestId("cloud-model-check-prov-a-m-user")).toBeInTheDocument();
    expect(within(grid).queryByTestId("cloud-model-check-prov-a-m2")).toBeNull();
    await user.click(screen.getByTestId("cloud-model-filter-prov-a-all"));
    expect(within(grid).getByTestId("cloud-model-check-prov-a-m2")).toBeInTheDocument();
  });
});
