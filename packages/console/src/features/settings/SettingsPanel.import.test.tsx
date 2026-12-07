import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SettingsPanel } from "./SettingsPanel";

/* 0.1.6 显式导入卡契约（delivery §5）：
 * - 路径输入 → 预览（POST /admin/import/preview）→ 候选/冲突/密钥不可迁移提示；
 * - 确认导入（confirmed:true）→ 结果文案；noop 无副本；
 * - 409 冲突清单显式呈现，不自动重试；覆盖导入须用户显式再按（overwrite:true）；
 * - 预览失败（invalid_import_source）如实呈现，不留旧预览。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const PREVIEW_OK = {
  source_fingerprint: "fp-1",
  upstreams: [
    { name: "relay-a", base_url: "https://relay-a.example", models: ["model-a", "model-b"], has_key: true },
    { name: "relay-b", base_url: "https://relay-b.example", models: ["model-c"], has_key: true },
  ],
  keys: { count: 2, migratable: false, note: "IF security.db 仅存 digest（不可逆哈希），明文密钥不可迁移" },
  conflicts: [],
  unparseable: [],
};

const CONFLICTS = {
  conflicts: [
    { name: "relay-a", kind: "upstream", reason: "同名 upstream 内容不同（base_url/models）" },
  ],
};

afterEach(() => {
  vi.unstubAllGlobals();
  delete (window as { store?: unknown }).store;
});

type Route = (path: string, init?: RequestInit) => Response | Promise<Response>;

function fetchRouter(route: Route) {
  return vi.fn(async (url: string | URL, init?: RequestInit) => {
    const path = typeof url === "string" ? url : url.pathname + url.search;
    return route(path, init);
  });
}

function renderPanel() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <SettingsPanel active={true} activeSeq={0} />
    </QueryClientProvider>,
  );
}

async function typePath(user: ReturnType<typeof userEvent.setup>, path: string) {
  await user.type(screen.getByLabelText("IF 配置根路径"), path);
}

describe("SettingsPanel 配置导入卡", () => {
  it("预览：POST source_path，呈现候选/密钥不可迁移/无冲突", async () => {
    const user = userEvent.setup();
    const calls: Array<{ path: string; body: unknown }> = [];
    const f = fetchRouter((path, init) => {
      if (path === "/admin/security/status") return jsonResponse({ active: false, policy: "off", enforced: false, key_count: 0, keys: [], password_set: false });
      if (path === "/admin/import/preview") {
        calls.push({ path, body: JSON.parse(String(init?.body)) });
        return jsonResponse(PREVIEW_OK);
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPanel();
    await typePath(user, "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText("relay-a")).toBeTruthy());
    expect(calls[0]).toEqual({ path: "/admin/import/preview", body: { source_path: "/tmp/ifroot" } });
    expect(screen.getByText(/密钥不可迁移/)).toBeTruthy();
    expect(screen.getByText("relay-b")).toBeTruthy();
  });

  it("预览失败：invalid_import_source 如实呈现且不留旧预览", async () => {
    const user = userEvent.setup();
    let fail = false;
    const f = fetchRouter((path) => {
      if (path === "/admin/security/status") return jsonResponse({ active: false, policy: "off", enforced: false, key_count: 0, keys: [], password_set: false });
      if (path === "/admin/import/preview") {
        if (fail) return jsonResponse({ error: "invalid_import_source", detail: "source_path 不是目录" }, 400);
        return jsonResponse(PREVIEW_OK);
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPanel();
    await typePath(user, "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText("relay-a")).toBeTruthy());
    fail = true;
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText(/预览失败/)).toBeTruthy());
    expect(screen.queryByText("relay-a")).toBeNull();
  });

  it("确认导入：confirmed:true → applied 文案；noop 无副本文案", async () => {
    const user = userEvent.setup();
    const applyCalls: Array<Record<string, unknown>> = [];
    let applied = false;
    const f = fetchRouter((path, init) => {
      if (path === "/admin/security/status") return jsonResponse({ active: false, policy: "off", enforced: false, key_count: 0, keys: [], password_set: false });
      if (path === "/admin/import/preview") return jsonResponse(PREVIEW_OK);
      if (path === "/admin/import/apply") {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        applyCalls.push(body);
        if (body.confirmed !== true) return jsonResponse({ error: "confirmation_required" }, 400);
        if (!applied) { applied = true; return jsonResponse({ status: "applied", imported_upstreams: ["relay-a", "relay-b"], skipped: [], fingerprint: "fp-1" }); }
        return jsonResponse({ status: "noop", imported_upstreams: [], skipped: [], fingerprint: "fp-1" });
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPanel();
    await typePath(user, "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText("relay-a")).toBeTruthy());
    await user.click(screen.getByRole("button", { name: "确认导入" }));
    await waitFor(() => expect(screen.getByText(/已导入/)).toBeTruthy());
    expect(applyCalls[0]).toEqual({ source_path: "/tmp/ifroot", confirmed: true, overwrite: false, expected_fingerprint: "fp-1" });
    expect(screen.getByText(/请在 AF 重新发放/)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "确认导入" }));
    await waitFor(() => expect(screen.getByText(/无副本|未变化|已是最新/)).toBeTruthy());
  });

  it("409 冲突：清单呈现不自动重试，覆盖导入须显式再按（overwrite:true）", async () => {
    const user = userEvent.setup();
    const applyCalls: Array<Record<string, unknown>> = [];
    const f = fetchRouter((path, init) => {
      if (path === "/admin/security/status") return jsonResponse({ active: false, policy: "off", enforced: false, key_count: 0, keys: [], password_set: false });
      if (path === "/admin/import/preview") return jsonResponse(PREVIEW_OK);
      if (path === "/admin/import/apply") {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        applyCalls.push(body);
        if (body.overwrite !== true) return jsonResponse({ error: "import_conflict", conflicts: CONFLICTS.conflicts }, 409);
        return jsonResponse({ status: "applied", imported_upstreams: ["relay-a", "relay-b"], skipped: [], fingerprint: "fp-1" });
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPanel();
    await typePath(user, "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText("relay-a")).toBeTruthy());
    await user.click(screen.getByRole("button", { name: "确认导入" }));
    await waitFor(() => expect(screen.getByText(/同名 upstream 内容不同/)).toBeTruthy());
    expect(applyCalls).toHaveLength(1); // 不自动重试
    expect(screen.queryByText("已导入")).toBeNull();
    await user.click(screen.getByRole("button", { name: "覆盖导入" }));
    await waitFor(() => expect(screen.getByText(/已导入/)).toBeTruthy());
    expect(applyCalls[1]).toEqual({ source_path: "/tmp/ifroot", confirmed: true, overwrite: true, expected_fingerprint: "fp-1" });
  });

  it("引擎模型冲突：fail-closed，不提供覆盖导入入口", async () => {
    const user = userEvent.setup();
    const applyCalls: Array<Record<string, unknown>> = [];
    const f = fetchRouter((path, init) => {
      if (path === "/admin/security/status") return jsonResponse({ active: false, policy: "off", enforced: false, key_count: 0, keys: [], password_set: false });
      if (path === "/admin/import/preview") return jsonResponse(PREVIEW_OK);
      if (path === "/admin/import/apply") {
        applyCalls.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
        return jsonResponse({
          error: "import_conflict",
          conflicts: [{ name: "relay-a", kind: "engine", reason: "模型 model-a 与引擎(engine) e1 声明冲突" }],
        }, 409);
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPanel();
    await typePath(user, "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText("relay-a")).toBeTruthy());
    await user.click(screen.getByRole("button", { name: "确认导入" }));
    await waitFor(() => expect(screen.getByText(/引擎\(engine\) e1 声明冲突/)).toBeTruthy());
    expect(screen.queryByRole("button", { name: "覆盖导入" })).toBeNull();
    expect(screen.getByText(/不可旁路/)).toBeTruthy();
    expect(applyCalls).toHaveLength(1);
  });
});

/* 0.1.8 ④：导入卡三域选择（config / observability / packs）——
 * 分段按钮切换域；观测域渲染聚合摘要（metadata-only），包域渲染清单 +
 * catalog 比对 guidance；域切换清空既有预览/裁决（I7 同型失效）。 */

const OBS_PREVIEW = {
  domain: "observability",
  source_fingerprint: "fp-obs-1",
  request_log: {
    rows: 3,
    first_ts: "2026-12-01T00:00:00Z",
    last_ts: "2026-12-02T00:00:00Z",
    truncated: false,
    models: [
      { model: "if-model-a", requests: 2, tokens_in: 100, tokens_in_cached: 10, tokens_out: 50 },
      { model: "if-model-b", requests: 1, tokens_in: 30, tokens_in_cached: 0, tokens_out: 20 },
    ],
  },
  power: { device_rows: 2, gpu_rows: 1, first_ts: "2026-12-01T00:00:00Z", last_ts: "2026-12-02T00:00:00Z" },
  token_stats: { sources: ["src-a"], days: 2 },
  security: { count: 4, migratable: false, note: "IF security.db 仅存 digest", present: true },
  partial: [],
  previous: null,
};

const PACKS_PREVIEW = {
  domain: "packs",
  source_fingerprint: "fp-packs-1",
  packs: [
    { pack_id: "llm.stub-echo", pack_version: "0.1.0", status: "installed", stage: "ready", error: null, installed_at: "2026-12-01T00:00:00Z", gpu_devices: null },
    { pack_id: "vl.demo-pack", pack_version: "0.1.0", status: "failed", stage: "failed", error: "engine spawn failed", installed_at: null, gpu_devices: null },
  ],
  catalog_match: [
    { pack_id: "llm.stub-echo", in_af_catalog: true, guidance: "在 AF 目录：可重复安装对齐" },
    { pack_id: "vl.demo-pack", in_af_catalog: false, guidance: "不在 AF 目录：仅记录，不重复安装" },
  ],
  previous: null,
};

describe("SettingsPanel 导入卡三域选择", () => {
  it("观测数据域：请求体含 domain，渲染行数/时间范围/模型聚合 + 密钥元数据", async () => {
    const user = userEvent.setup();
    const calls: Array<{ path: string; body: unknown }> = [];
    const f = fetchRouter((path, init) => {
      if (path === "/admin/security/status") return jsonResponse({ active: false, policy: "off", enforced: false, key_count: 0, keys: [], password_set: false });
      if (path === "/admin/import/preview") {
        calls.push({ path, body: JSON.parse(String(init?.body)) });
        return jsonResponse(OBS_PREVIEW);
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPanel();
    await user.click(screen.getByRole("button", { name: "观测数据" }));
    await typePath(user, "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText(/请求 3 条/)).toBeTruthy());
    expect(calls[0].body).toEqual({ source_path: "/tmp/ifroot", domain: "observability" });
    expect(screen.getByText(/2026-12-01T00:00:00Z/)).toBeTruthy();
    expect(screen.getByText("if-model-a")).toBeTruthy();
    expect(screen.getByText("if-model-b")).toBeTruthy();
    expect(screen.getByText(/密钥 4 把/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "覆盖导入" })).toBeNull();
  });

  it("已装能力包域：渲染包清单（状态徽章）+ catalog 比对 guidance", async () => {
    const user = userEvent.setup();
    const f = fetchRouter((path) => {
      if (path === "/admin/security/status") return jsonResponse({ active: false, policy: "off", enforced: false, key_count: 0, keys: [], password_set: false });
      if (path === "/admin/import/preview") return jsonResponse(PACKS_PREVIEW);
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPanel();
    await user.click(screen.getByRole("button", { name: "已装能力包" }));
    await typePath(user, "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText("llm.stub-echo")).toBeTruthy());
    expect(screen.getByText("vl.demo-pack")).toBeTruthy();
    expect(screen.getByText("failed")).toBeTruthy();
    expect(screen.getByText(/不在 AF 目录：仅记录，不重复安装/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "覆盖导入" })).toBeNull();
  });

  it("域切换清空既有预览/裁决（I7 同型失效）", async () => {
    const user = userEvent.setup();
    const f = fetchRouter((path) => {
      if (path === "/admin/security/status") return jsonResponse({ active: false, policy: "off", enforced: false, key_count: 0, keys: [], password_set: false });
      if (path === "/admin/import/preview") return jsonResponse(PREVIEW_OK);
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPanel();
    await typePath(user, "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText("relay-a")).toBeTruthy());
    await user.click(screen.getByRole("button", { name: "观测数据" }));
    expect(screen.queryByText("relay-a")).toBeNull();
    expect(screen.queryByRole("button", { name: "确认导入" })).toBeNull();
  });

  it("观测数据域确认导入：请求体带 domain，verdict 用域文案", async () => {
    const user = userEvent.setup();
    const applyCalls: Array<Record<string, unknown>> = [];
    const f = fetchRouter((path, init) => {
      if (path === "/admin/security/status") return jsonResponse({ active: false, policy: "off", enforced: false, key_count: 0, keys: [], password_set: false });
      if (path === "/admin/import/preview") return jsonResponse(OBS_PREVIEW);
      if (path === "/admin/import/apply") {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        applyCalls.push(body);
        return jsonResponse({ status: "applied", fingerprint: "fp-obs-1", applied_at: "2026-12-07T00:00:00Z", summary: { rows: 3, device_rows: 2, gpu_rows: 1, days: 2 } });
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPanel();
    await user.click(screen.getByRole("button", { name: "观测数据" }));
    await typePath(user, "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText(/请求 3 条/)).toBeTruthy());
    await user.click(screen.getByRole("button", { name: "确认导入" }));
    await waitFor(() => expect(screen.getByText(/观测数据台账/)).toBeTruthy());
    expect(applyCalls[0]).toEqual({ source_path: "/tmp/ifroot", confirmed: true, overwrite: false, expected_fingerprint: "fp-obs-1", domain: "observability" });
  });
});

describe("终审 I4：合法部分源渲染 + 域切换竞态", () => {
  it("token-stats-only 源（request_log=null）渲染摘要不崩", async () => {
    const user = userEvent.setup();
    const f = fetchRouter((path) => {
      if (path === "/admin/security/status") return jsonResponse({ active: false, policy: "off", enforced: false, key_count: 0, keys: [], password_set: false });
      if (path === "/admin/import/preview") return jsonResponse({
        domain: "observability",
        source_fingerprint: "fp-tokenonly",
        request_log: null,
        power: null,
        token_stats: { sources: ["src-a"], days: 2 },
        security: { count: 1, migratable: false, note: "IF security.db 仅存 digest", present: true },
        partial: ["request_log.db 缺席（无请求历史可聚合）"],
        previous: null,
      });
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPanel();
    await user.click(screen.getByRole("button", { name: "观测数据" }));
    await typePath(user, "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText(/token 统计 1 源 2 天/)).toBeTruthy());
    expect(screen.getByText(/request_log.db 缺席/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "确认导入" })).toBeTruthy();
  });

  it("域切换后迟到的预览响应不得回填（竞态失效）", async () => {
    const user = userEvent.setup();
    let resolveObs: ((r: Response) => void) | null = null;
    const f = fetchRouter((path, init) => {
      if (path === "/admin/security/status") return jsonResponse({ active: false, policy: "off", enforced: false, key_count: 0, keys: [], password_set: false });
      if (path === "/admin/import/preview") {
        const body = JSON.parse(String(init?.body)) as { domain?: string };
        if (body.domain === "observability") {
          return new Promise<Response>((r) => { resolveObs = r; });
        }
        return new Response(null, { status: 404 });
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPanel();
    await user.click(screen.getByRole("button", { name: "观测数据" }));
    await typePath(user, "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    // 预览在途 → 切域（失效语义应使在途响应作废）
    await user.click(screen.getByRole("button", { name: "已装能力包" }));
    resolveObs?.(jsonResponse(OBS_PREVIEW));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText(/请求 3 条/)).toBeNull();
  });
});
