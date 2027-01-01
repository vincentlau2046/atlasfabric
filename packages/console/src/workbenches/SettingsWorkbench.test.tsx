/* S7-⑥ 系统设置工作台（O5 设计 §3.6）：鉴权 all|off + sk-af-* 签发/吊销
 * （一键填试验台内存会话 S7-⑦）+ 三协议免摩擦试验台 + 默认折叠高级诊断。 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
  diag?: unknown;
  upgrade?: unknown;
  diagCalls?: number[];
  version?: { instance: string; config_version: string };
  exportBody?: unknown;
  diffBody?: { diff: string[] };
  snapshots?: { snapshots: unknown[] };
  calls?: { path: string; method: string }[];
} = {}) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
    const path = url.pathname;
    const method = init?.method ?? "GET";
    opts.calls?.push({ path, method });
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
      return jsonResponse({ instance: opts.version?.instance ?? "i",
        config_version: opts.version?.config_version ?? "c", revisions: {}, integrity: {} });
    }
    if (path === "/admin/config/export") {
      return jsonResponse(opts.exportBody ?? {
        atlasfabric_export: 1, version: "0.1.44",
        profiles: { p1: { kind: "cloud" } }, bindings: {}, keys: [], secrets: {},
      });
    }
    if (path === "/admin/config/diff") return jsonResponse(opts.diffBody ?? { diff: [] });
    if (path === "/admin/config/snapshots") return jsonResponse(opts.snapshots ?? { snapshots: [] });
    if (path === "/admin/config/restore") return jsonResponse({ restored: true, restored_domains: ["profiles"], note: "" });
    if (path === "/admin/network") {
      return jsonResponse({
        schema_version: 1, revision: 0, config_exists: false, config_valid: true, error_code: null,
        saved: { mode: "direct", http: null, https: null, no_proxy: [], ca_bundle: null, credential_set: false, credential_id: null, providers: {} },
        runtime: {
          egress_stage: "n4_managed_egress", effective_mode: "direct", mode_source: "default",
          overridden_by: null, cli_proxy_mode: null,
          env_snapshot: { proxy_mode: null, http_proxy: null, https_proxy: null, all_proxy: null, no_proxy_set: false, wildcard_bypass: false },
          restart_required: false, scope_note: "覆盖推理与辅助远端。",
        },
        available_ca_bundles: [], registered_providers: [], warnings: [],
      });
    }
    if (path === "/v1/chat/completions" || path === "/v1/messages" || path === "/v1/responses") {
      return opts.infer ? opts.infer(path) : jsonResponse({ choices: [{ message: { content: "pong" } }] });
    }
    if (path === "/admin/ops/reconcile" || path === "/admin/ops/reset") {
      return jsonResponse({ actions: [], stopped: [] });
    }
    if (path.startsWith("/admin/upgrade/") && opts.upgrade) {
      return jsonResponse(opts.upgrade);
    }
    if (path === "/admin/diagnostics") {
      opts.diagCalls?.push(1);
      return jsonResponse(opts.diag ?? {
        generated_at: "2026-12-17T00:00:00+00:00", ok: false,
        domains: {
          runtime: { ok: true, items: [{ check: "gateway_version", ok: true, detail: "atlasfabric_gateway 0.1.41" }] },
          gateway: { ok: true, items: [{ check: "lock_present", ok: true, detail: "lock pid=1 port=9200" }] },
          engines: { ok: true, items: [{ check: "engines_config", ok: true, detail: "0 引擎" }] },
          cloud: { ok: true, items: [{ check: "providers", ok: true, detail: "0 provider（启用 0）" }] },
          storage: { ok: true, items: [{ check: "request_log_db", ok: true, detail: "在位" }] },
          tray: { ok: true, items: [{ check: "tray_helper", ok: true, detail: "无头环境——自检自跳过" }] },
          config_refs: { ok: false, items: [
            { check: "pools_config_parses", ok: true, detail: "pools 配置解析 OK（1 池）" },
            { check: "pool_reference_integrity", ok: false,
              detail: "pool fabric-web 候选 c1 → cloud provider ghost 不存在",
              next_step: "修正或删除悬空候选（#/settings）" } ] },
        } });
    }
    return jsonResponse({}, 404);
  }));
}

/** jsdom 缺 File.text()（浏览器全域支持）——测试面补齐读法。 */
function withText(file: File, body: string): File {
  Object.defineProperty(file, "text", { value: async () => body, configurable: true });
  return file;
}

function renderBench() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const r = render(<QueryClientProvider client={qc}><SettingsWorkbench /></QueryClientProvider>);
  return { ...r, qc };   // qc 暴露供版本代推进（refetchQueries，同 configSync 惯例）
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

/* ── Q06 访问保护三态（0.1.42 T2，F06 收口） ── */
describe("Q06 访问保护三态", () => {
  it("enforced+有效密钥 → 单一状态「已启用 API 密钥保护（1 把有效密钥）」；矛盾并列消除；按钮文案改口且走既有写口", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubAll({ posts });
    const user = userEvent.setup();
    renderBench();
    const st = await screen.findByTestId("settings-protection-status");
    expect(st.textContent).toContain("已启用 API 密钥保护（1 把有效密钥）");
    expect(st.textContent).not.toContain("未初始化");   // F06：矛盾并列消除
    expect(st.textContent).not.toContain("已拦截");
    // 按钮文案改口（语义零变更——同写口 /admin/security/enable）
    await user.click(screen.getByTestId("settings-protection-enable"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/security/enable")).toBe(true));
    await user.click(screen.getByTestId("settings-protection-disable"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/security/enable"
      && (p.body as Record<string, unknown>).enforce === false)).toBe(true));
  });

  it("enforced+0 有效密钥 → 「密钥保护已开启 · 暂无有效密钥」（即将全拦提示）", async () => {
    stubAll({ security: { active: true, policy: "all", enforced: true, key_count: 0, effective_keys: 0, keys: [] } });
    renderBench();
    const st = await screen.findByTestId("settings-protection-status");
    expect(st.textContent).toContain("密钥保护已开启 · 暂无有效密钥");
  });

  it("未强制 → 「本机免密调用中」", async () => {
    stubAll({ security: { active: true, policy: "off", enforced: false, key_count: 0, effective_keys: 0, keys: [] } });
    renderBench();
    const st = await screen.findByTestId("settings-protection-status");
    expect(st.textContent).toContain("本机免密调用中");
  });

  it("签发回显刷新页面即清（不落 localStorage）", async () => {
    stubAll();
    const user = userEvent.setup();
    const { unmount } = renderBench();
    await user.click(await screen.findByTestId("settings-key-create"));
    expect(await screen.findByTestId("settings-key-reveal").then((r) => r.textContent))
      .toContain("sk-af-new-issued");
    // 全部 localStorage 键值扫描：零明文
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i)!;
      expect(localStorage.getItem(k)).not.toContain("sk-af-new-issued");
    }
    unmount();
    renderBench();   // 「刷新页面」= 全新挂载（React state 即签发态全部清空）
    await screen.findByTestId("settings-auth-badges");
    expect(screen.queryByTestId("settings-key-reveal")).toBeNull();
  });

  it("吊销最后一把 → confirm 强提示文案钉", async () => {
    stubAll();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("settings-auth-badges");
    await waitFor(() => expect(screen.getByTestId("settings-key-revoke-k1")).toBeInTheDocument());
    await user.click(screen.getByTestId("settings-key-revoke-k1"));
    expect(confirmSpy.mock.calls[0]?.[0]).toContain("最后一把有效密钥");
    expect(confirmSpy.mock.calls[0]?.[0]).toContain("全部推理请求将 401");
  });
});


/* ── Q07 自助诊断卡（0.1.42 T3） ── */
describe("Q07 自助诊断卡", () => {
  it("逐域渲染+异常项 next_step 可点击（# 路由转链接）+重新检查 refetch+写操作隔离手动维护", async () => {
    const diagCalls: number[] = [];
    stubAll({ diagCalls });
    const user = userEvent.setup();
    renderBench();
    const card = await screen.findByTestId("settings-diagnostics-card");
    expect(card.textContent).toContain("atlasfabric_gateway 0.1.41");
    expect(card.textContent).toContain("cloud provider ghost 不存在");
    const link = screen.getByTestId("diag-next-step-config_refs");
    expect(link).toHaveAttribute("href", "#/settings");
    // 重新检查 → 第二次拉取
    await user.click(screen.getByTestId("settings-diagnostics-refresh"));
    await waitFor(() => expect(diagCalls.length).toBe(2));
    // 写操作隔离：reconcile/reset 仍在高级诊断折叠区内（默认不可见）
    expect(screen.queryByTestId("settings-ops-reconcile")).toBeNull();
  });
});


/* Q09 T1/T2（0.1.44 工单 39cc）：配置备份与恢复——脱敏导出/差异预览/
 * 草稿守卫三动作（绝不静默覆盖）/快照 CAS 恢复（二次确认）。 */
describe("Q09 配置备份与恢复", () => {
  const EXPORT = {
    atlasfabric_export: 1, version: "0.1.44",
    profiles: { p1: { kind: "cloud" }, p2: { kind: "cloud" } },
    bindings: {}, keys: [{ id: "k1", digest: "aa" }], secrets: {},
  };

  it("导出按钮真实拉取 /admin/config/export；上传对端导出 → 草稿+差异行带生效方式标注", async () => {
    const calls: { path: string; method: string }[] = [];
    stubAll({ calls, diffBody: { diff: ["profiles: 移除 p2", "keys: 新增 k9"] } });
    // jsdom 无 URL.createObjectURL——stub 以断言下载真实发生（Blob 携导出体）
    const createObjectURL = vi.fn(() => "blob:mock");
    const revokeObjectURL = vi.fn();
    Object.defineProperty(URL, "createObjectURL", { value: createObjectURL, configurable: true });
    Object.defineProperty(URL, "revokeObjectURL", { value: revokeObjectURL, configurable: true });
    const user = userEvent.setup();
    renderBench();
    await user.click(await screen.findByTestId("settings-config-export"));
    await waitFor(() => expect(calls.some((c) => c.path === "/admin/config/export" && c.method === "GET")).toBe(true));
    expect(await screen.findByTestId("settings-config-note")).toHaveTextContent("导出已下载");
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:mock");

    // 上传对端导出 → 草稿在场 + 差异预览（profiles 行 → 热生效徽章）
    const peer = { ...EXPORT, profiles: { p1: { kind: "cloud" } } };
    const file = withText(new File([JSON.stringify(peer)], "peer.json", { type: "application/json" }),
      JSON.stringify(peer));
    await act(async () => {
      fireEvent.change(screen.getByTestId("settings-config-upload"),
        { target: { files: [file] } });
    });
    expect(await screen.findByTestId("settings-draft-note")).toHaveTextContent("peer.json");
    const diff = await screen.findByTestId("settings-config-diff");
    expect(diff.textContent).toContain("profiles: 移除 p2");
    expect(screen.getByTestId("settings-config-state")).toHaveTextContent("未保存");
  });

  it("双标签页冲突：远端推进 ∧ 草稿在场 → 冲突态三动作（绝不静默覆盖）", async () => {
    const calls: { path: string; method: string }[] = [];
    const ver = { instance: "i1", config_version: "c1" };
    stubAll({ calls, version: ver, diffBody: { diff: ["profiles: 变更"] } });
    const user = userEvent.setup();
    const { qc } = renderBench();
    await screen.findByTestId("workbench-settings");
    const file = withText(new File([JSON.stringify(EXPORT)], "peer.json", { type: "application/json" }),
      JSON.stringify(EXPORT));
    await act(async () => {
      fireEvent.change(screen.getByTestId("settings-config-upload"),
        { target: { files: [file] } });
    });
    expect(await screen.findByTestId("settings-draft-note")).toHaveTextContent("peer.json");
    await waitFor(() => expect(screen.getByTestId("settings-draft-note")).toHaveTextContent("基线 c1"));

    // 远端推进（c2）→ 版本 query 重取（refetchQueries 驱动，同 configSync 惯例）
    ver.config_version = "c2";
    await act(async () => { await qc.refetchQueries({ queryKey: ["af-config-version"] }); });
    console.log("DBG-CONFLICT state=", screen.queryByTestId("settings-config-state")?.textContent,
                "note=", screen.queryByTestId("settings-draft-note")?.textContent,
                "conflictBox=", !!screen.queryByTestId("settings-draft-conflict"));
    const conflict = await screen.findByTestId("settings-draft-conflict");
    expect(conflict).toBeInTheDocument();
    expect(screen.getByTestId("settings-config-state")).toHaveTextContent("冲突");
    // 草稿未被静默覆盖（内容仍渲染、基线仍 c1）
    expect(screen.getByTestId("settings-draft-note")).toHaveTextContent("基线 c1");

    // [对比差异] → 重算 diff POST；[保留草稿重刷基线] → 冲突解除草稿保留
    await user.click(screen.getByTestId("settings-draft-compare"));
    await waitFor(() => expect(calls.some((c) => c.path === "/admin/config/diff" && c.method === "POST")).toBe(true));
    await user.click(screen.getByTestId("settings-draft-rebase"));
    await waitFor(() => expect(screen.queryByTestId("settings-draft-conflict")).toBeNull());
    expect(screen.getByTestId("settings-draft-note")).toHaveTextContent("基线 c2");

    // [放弃草稿加载最新] → 草稿消失 + af- 投影失效（重取 export）
    await user.click(screen.getByTestId("settings-draft-discard"));
    await waitFor(() => expect(screen.queryByTestId("settings-draft-note")).toBeNull());
  });

  it("快照恢复：二次确认后 POST restore（expected=快照域代）；409 逐域如实呈现", async () => {
    const calls: { path: string; method: string }[] = [];
    const posts: { path: string; body: Record<string, unknown> }[] = [];
    stubAll({
      calls,
      posts: posts as never,
      snapshots: { snapshots: [{ name: "snap-20261217T120000-ab12", created_at: "t",
        revisions: { profiles: 3, bindings: 2, keys: 1 }, files: ["profiles.json"] }] },
    });
    const user = userEvent.setup();
    const confirm = vi.spyOn(window, "confirm");
    renderBench();
    const row = await screen.findByTestId("settings-config-snapshots");
    expect(row.textContent).toContain("snap-20261217T120000-ab12");

    // 第一次确认拒绝 → 零 POST
    confirm.mockReturnValueOnce(false);
    await user.click(screen.getByTestId("settings-snapshot-restore-snap-20261217T120000-ab12"));
    expect(posts.filter((p) => p.path === "/admin/config/restore")).toEqual([]);

    // 两次确认 → POST restore 携 expected（快照域代摘要）
    confirm.mockReturnValueOnce(true).mockReturnValueOnce(true);
    await user.click(screen.getByTestId("settings-snapshot-restore-snap-20261217T120000-ab12"));
    await waitFor(() => expect(posts.some((p) => p.path === "/admin/config/restore")).toBe(true));
    const body = posts.find((p) => p.path === "/admin/config/restore")?.body ?? {};
    expect(body.snapshot).toBe("snap-20261217T120000-ab12");
    expect(body.expected).toEqual({ profiles: 3, bindings: 2, keys: 1 });
    expect(await screen.findByTestId("settings-config-note")).toHaveTextContent("已恢复域");
    confirm.mockRestore();
  });
});

it("separates the installed, running and page builds and checks without installing", async () => {
  const calls: { path: string; method: string }[] = [];
  // 桩值动态派生自 checkout 产品版本（0.1.57 起根治 bump churn：installed=
  // checkout 版、latest=patch+1——页面构建随 checkout 同值，getAllByText 合法共存）
  // jsdom 环境 process.cwd/import.meta.url 不可靠——以 vitest 提供的测试文件
  // 绝对路径定位仓根（workbenches→src→console→仓根），再读产品版本。
  const fs = await import("node:fs");
  const path = await import("node:path");
  const repoRoot = path.resolve(
    path.dirname(expect.getState().testPath ?? "."), "..", "..", "..", "..");
  const pkgPath = path.join(repoRoot, "packages", "product", "package.json");
  const pkg = JSON.parse(fs.readFileSync(pkgPath, "utf8")) as { version: string };
  const installedV = pkg.version;
  const latestV = installedV.replace(/(\d+)$/, (m) => String(Number(m) + 1));
  stubAll({ calls, upgrade: {
    installed: installedV, running: "0.1.48", runtime: null,
    latest: latestV, update_available: true, restart_required: true, stale: false,
  } });
  renderBench();
  // bump 后页面版本与 npm 最新桩值同值——以「运行网关」行等待报告载入（防竞态），
  // 页面/安装包同值断言改 getAllByText（合法共存，分离语义不变）
  expect(await screen.findByText("0.1.48")).toBeInTheDocument();
  expect(screen.getAllByText(installedV).length).toBeGreaterThanOrEqual(1);
  expect(screen.getByText(latestV)).toBeInTheDocument();
  // 页面/安装包/运行网关三行结构在场（bump 后页面与安装包同值，逐值断言已上移）
  expect(screen.getByText("当前页面")).toBeInTheDocument();
  expect(screen.getByText("安装包")).toBeInTheDocument();
  expect(screen.getByText("运行网关")).toBeInTheDocument();
  expect(screen.getByText(/请核对实例后重启/)).toBeInTheDocument();
  expect(screen.getByText(/请刷新页面/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "检查更新" }));
  await waitFor(() => expect(calls.filter((entry) => entry.method === "POST")).toEqual([
    { path: "/admin/upgrade/check", method: "POST" },
  ]));
});
