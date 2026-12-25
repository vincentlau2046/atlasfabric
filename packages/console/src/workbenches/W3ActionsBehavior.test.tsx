// W3（FR-23/AC-23）行为钉：双击恰一次写（同步锁）、409 冲突三动作不自动重发、
// Cloud 409 清 apiKey、网络/5xx 四分类读回、probe/save 互斥（评审①）。
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LocalWorkbench } from "./LocalWorkbench";
import { CloudWorkbench } from "./CloudWorkbench";
import { resetGuardsForTest } from "../lib/useSaveGuard";
import { resetDirtyForTest } from "../lib/dirtyForm";

afterEach(() => {
  vi.unstubAllGlobals();
  resetGuardsForTest();
  resetDirtyForTest();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

// ---------- Local ----------
const STATUS_OK = { name: "af", version: "0.1.2", started_at: "", upstreams: 0, requests_total: 0, capabilities: { engine_domain: true, gpu: true } };
const ENGINES = {
  revision: 4,
  engines: { e1: { type: "generic", models: ["lm-1"], port: 9301, gpu_role: "exclusive",
    launch: { argv: ["llama-server", "-m", "m.gguf", "--port", "{port}"] },
    params: { ctx_size: 8192, batch_size: 128 }, idle_timeout_s: 1800, anthropic_native: true } },
};
const RUNTIME = { engines: { e1: { type: "generic", models: ["lm-1"], port: 9301,
  ownership: "owned", pid: 1, health: "healthy", error: false } }, switch_target: null };

function stubLocal(opts: { putStatus?: number; putBody?: unknown; putThrow?: boolean;
  configOverride?: unknown; readbackConfig?: unknown; readbackThrow?: boolean;
  puts?: unknown[] } = {}) {
  let configGets = 0;   // GET #1=mount 基线；#2+=保存后读回（W3 P4 四分类比对）
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
    const path = url.pathname;
    const method = init?.method ?? "GET";
    if (path === "/api/status") return jsonResponse(STATUS_OK);
    if (path === "/admin/engines" && method === "GET") {
      configGets += 1;
      if (configGets > 1 && opts.readbackThrow) throw new TypeError("readback down");
      if (configGets > 1 && opts.readbackConfig !== undefined) return jsonResponse(opts.readbackConfig);
      return jsonResponse(opts.configOverride ?? ENGINES);
    }
    if (path === "/admin/engines" && method === "PUT") {
      if (opts.putThrow) { await Promise.resolve(); throw new TypeError("network down"); }
      opts.puts?.push(JSON.parse(String(init?.body)));
      if (opts.putStatus != null && opts.putStatus !== 200) return jsonResponse(opts.putBody ?? {}, opts.putStatus);
      return jsonResponse({ revision: 5, engines: (JSON.parse(String(init?.body)) as { engines: unknown }).engines });
    }
    if (path === "/api/engines") return jsonResponse(RUNTIME);
    if (path === "/api/gpu") return jsonResponse({ mode: "idle", exclusive: [], shared: [], source: "x", vram_used_mb: null, vram_total_mb: null, util_pct: null, host: { source: "x", state: "ok", gpus: [] } });
    if (path === "/admin/deploy/options") return jsonResponse({ capabilities: [], engines: [], platform: { os: "linux", arch: "x64", nvidia: false } });
    if (path === "/admin/packs/catalog") return jsonResponse({ packs: [] });
    if (path === "/admin/packs/status") return jsonResponse({ packs: [] });
    if (path === "/admin/packs/policy") return jsonResponse({ max_model_parameters_b: 4, system_reserved_memory_mb: 8192 });
    return jsonResponse({}, 404);
  }));
}

function renderLocal() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><LocalWorkbench /></QueryClientProvider>);
}

describe("W3 Local 行为钉", () => {
  it("AC-23 双击保存：同 tick 双击 → PUT 恰 1 次", async () => {
    const puts: unknown[] = [];
    stubLocal({ puts });
    renderLocal();
    const btn = await screen.findByTestId("param-save");
    await waitFor(() => expect(btn).not.toBeDisabled());   // 草稿就绪
    fireEvent.click(btn);
    fireEvent.click(btn);                                   // 同 tick 第二击（无 await 隔帧）
    await waitFor(() => expect(puts.length).toBe(1));
    await new Promise((r) => setTimeout(r, 60));
    expect(puts.length).toBe(1);                            // 不多发
  });

  it("409 冲突：保留编辑+三动作面板；重锚不自动重发（写计数不增）", async () => {
    const puts: unknown[] = [];
    stubLocal({ puts, putStatus: 409, putBody: { current_revision: 7 } });
    renderLocal();
    const btn = await screen.findByTestId("param-save");
    await waitFor(() => expect(btn).not.toBeDisabled());
    fireEvent.click(btn);
    const panel = await screen.findByTestId("local-conflict-panel");
    expect(panel).toBeInTheDocument();
    await waitFor(() => expect(puts.length).toBe(1));
    fireEvent.click(screen.getByTestId("local-conflict-reanchor"));
    await waitFor(() => expect(screen.getByTestId("param-save-note").textContent).toContain("已重锚"));
    expect(puts.length).toBe(1);                            // 处置不自动重发
  });

  it("网络失败 → 四分类读回=已应用（写计数仍 1，不自动重发）", async () => {
    const puts: unknown[] = [];
    // mount=revision 4 基线；读回 revision 5 + e1 与草稿预期一致 → applied
    const applied = { revision: 5, engines: ENGINES.engines };
    stubLocal({ putThrow: true, readbackConfig: applied, puts });
    renderLocal();
    const btn = await screen.findByTestId("param-save");
    await waitFor(() => expect(btn).not.toBeDisabled());
    fireEvent.click(btn);
    await waitFor(() => expect(screen.getByTestId("param-save-note").textContent).toContain("已应用"));
    expect(puts.length).toBe(0);                            // PUT 抛错=0 次抵达；无自动重发
  });

  it("HTTP 500 → 读回 revision 未推进=未变化（非静默吞）", async () => {
    const puts: unknown[] = [];
    stubLocal({ putStatus: 500, putBody: {}, puts });
    renderLocal();
    const btn = await screen.findByTestId("param-save");
    await waitFor(() => expect(btn).not.toBeDisabled());
    fireEvent.click(btn);
    await waitFor(() => expect(screen.getByTestId("param-save-note").textContent).toContain("未变化"));
  });

  it("读回失败=无法确认 → 保存禁用+「重新核对」只读可用", async () => {
    stubLocal({ putThrow: true, readbackThrow: true });
    renderLocal();
    const btn = await screen.findByTestId("param-save");
    await waitFor(() => expect(btn).not.toBeDisabled());
    fireEvent.click(btn);
    const banner = await screen.findByTestId("local-verify-banner");
    expect(banner.textContent).toContain("无法确认");
    expect(btn).toBeDisabled();
    // 读回恢复（配置可取，revision 推进+字段一致）→ 重新核对 → 已应用
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ revision: 5, engines: ENGINES.engines })));
    fireEvent.click(screen.getByTestId("local-reverify"));
    await waitFor(() => expect(screen.getByTestId("local-verify-banner").textContent).toContain("已应用"));
    expect(btn).not.toBeDisabled();
  });
});

// ---------- Cloud ----------
const PROVIDERS = { providers: [{ name: "prov-a", enabled: true, display_name: "Provider A（合成示例）",
  preset_id: "synth-a", openai_base: "https://a.example/v1", anthropic_base: "https://a.example/anthropic",
  enabled_models: ["m1"], model_specs: [{ id: "m1" }, { id: "m2" }], aliases: {},
  key_env_var: "AF_KEY_PROV_A", key_env_set: true, key_source: "env",
  candidates: [], routable_count: 1, model_count: 2, config_fingerprint: "fp-1" }],
  models: [{ provider: "prov-a", model_id: "m1", openai_available: true, anthropic_available: true }],
  total_cloud_models: 1 };

function stubCloud(opts: { updateStatus?: number; updateThrow?: boolean; hangProbe?: boolean;
  posts?: { path: string; body: unknown }[]; providersOverride?: unknown } = {}) {
  let releaseProbe: (() => void) | null = null;
  const probeGate = opts.hangProbe ? new Promise<void>((r) => { releaseProbe = r; }) : null;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
    const path = url.pathname;
    const method = init?.method ?? "GET";
    if (method === "POST" || method === "DELETE") {
      opts.posts?.push({ path, body: init?.body ? JSON.parse(String(init.body)) : null });
    }
    if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
    if (path === "/admin/cloud/providers") {
      if (method === "GET") return jsonResponse(opts.providersOverride ?? PROVIDERS);
      return jsonResponse({ ok: true });
    }
    if (path === "/admin/profiles") return jsonResponse({ revision: 1, profiles: {} });
    if (path === "/admin/bindings") return jsonResponse({ revision: 1, bindings: {} });
    if (path === "/admin/oauth/accounts") return jsonResponse({ accounts: [] });
    if (path === "/admin/quota") return jsonResponse({ generated_at: "t", window_ttl_s: 60, providers: {} });
    if (path === "/admin/quota/refresh") return jsonResponse({ ok: true });
    if (path === "/admin/cloud/presets") return jsonResponse({ presets: [] });
    if (path === "/admin/cloud/provider-test") {
      if (probeGate) await probeGate;
      return jsonResponse({ ok: true, key_set: true, results: [{ status: "ok", pass: true, message: "连通正常" }] });
    }
    if (path === "/admin/cloud/provider-models") return jsonResponse({ ok: true });
    if (path === "/admin/cloud/discover") return jsonResponse({ status: "ok", cloud_models: 0, models: [] });
    if (path === "/admin/cloud/provider-update") {
      if (opts.updateThrow) { await Promise.resolve(); throw new TypeError("network down"); }
      if (opts.updateStatus === 409) return jsonResponse({ error: "config_conflict" }, 409);
      if (opts.updateStatus != null) return jsonResponse({}, opts.updateStatus);
      return jsonResponse({ ok: true });
    }
    if (path === "/admin/cloud/provider-alias") return jsonResponse({ ok: true });
    return jsonResponse({}, 404);
  }));
  return { releaseProbe: () => releaseProbe?.() };
}

function renderCloud() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><CloudWorkbench /></QueryClientProvider>);
}

describe("W3 Cloud 行为钉", () => {
  it("AC-23 双击保存：同 tick 双击 → provider-update 恰 1 次", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubCloud({ posts });
    renderCloud();
    const btn = await screen.findByTestId("cloud-save-prov-a");
    fireEvent.click(btn);
    fireEvent.click(btn);
    await waitFor(() => expect(posts.filter((p) => p.path === "/admin/cloud/provider-update").length).toBe(1));
    await new Promise((r) => setTimeout(r, 60));
    expect(posts.filter((p) => p.path === "/admin/cloud/provider-update").length).toBe(1);
  });

  it("409 冲突：apiKey 输入清空（改现行保留行为）+冲突面板+不自动重发", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubCloud({ posts, updateStatus: 409 });
    renderCloud();
    const keyInput = await screen.findByTestId("cloud-api-key-prov-a") as HTMLInputElement;
    await act(async () => {
      fireEvent.change(keyInput, { target: { value: "sk-synth-new" } });
    });
    const btn = screen.getByTestId("cloud-save-prov-a");
    fireEvent.click(btn);
    const panel = await screen.findByTestId("cloud-conflict-panel-prov-a");
    expect(panel).toBeInTheDocument();
    await waitFor(() => expect(keyInput.value).toBe(""));   // P2：清空秘密输入
    expect(posts.filter((p) => p.path === "/admin/cloud/provider-update").length).toBe(1);
  });

  it("探测与保存互斥（评审①）：探测挂起时保存零写请求", async () => {
    const posts: { path: string; body: unknown }[] = [];
    const { releaseProbe } = stubCloud({ posts, hangProbe: true });
    renderCloud();
    const probeBtn = await screen.findByTestId("cloud-probe-prov-a");
    fireEvent.click(probeBtn);
    await waitFor(() => expect(screen.getByTestId("cloud-probe-result-prov-a").textContent).toContain("探测中"));
    fireEvent.click(screen.getByTestId("cloud-save-prov-a"));
    await new Promise((r) => setTimeout(r, 80));
    expect(posts.filter((p) => p.path === "/admin/cloud/provider-update").length).toBe(0);
    await act(async () => { releaseProbe(); });
    await waitFor(() => expect(screen.getByTestId("cloud-probe-result-prov-a").textContent).toContain("连通正常"));
    fireEvent.click(screen.getByTestId("cloud-save-prov-a"));
    await waitFor(() => expect(posts.filter((p) => p.path === "/admin/cloud/provider-update").length).toBe(1));
  });

  it("网络失败 → 四分类读回（fingerprint 未推进=未变化）+不自动重发", async () => {
    const posts: { path: string; body: unknown }[] = [];
    stubCloud({ posts, updateThrow: true });
    renderCloud();
    const btn = await screen.findByTestId("cloud-save-prov-a");
    fireEvent.click(btn);
    await waitFor(() => expect(screen.getByTestId("cloud-save-note-prov-a").textContent).toContain("未变化"));
    // 失败尝试本身计 1；不自动重发=计数停在此值
    expect(posts.filter((p) => p.path === "/admin/cloud/provider-update").length).toBe(1);
  });
});

// ---------- C2/C3（增量票）：锁表覆盖写口测试 + A1/A2 回归入库 ----------
const EXPORT_BODY = { atlasfabric_export: 1, version: "0.1.62",
  profiles: {}, bindings: {}, keys: [], secrets: {} };
describe("W3 C2 settings-config:write 双击恰一次写", () => {
  it("reconcile 双击 → /admin/ops/reconcile 恰 1 次", async () => {
    const posts: { path: string; method: string }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      const method = init?.method ?? "GET";
      if (method === "POST") posts.push({ path, method });
      if (path === "/api/status") return jsonResponse(STATUS_OK);
      if (path === "/admin/engines") return jsonResponse(ENGINES);
      if (path === "/api/engines") return jsonResponse(RUNTIME);
      if (path === "/api/gpu") return jsonResponse({ mode: "idle", exclusive: [], shared: [], source: "x", vram_used_mb: null, vram_total_mb: null, util_pct: null, host: { source: "x", state: "ok", gpus: [] } });
      if (path === "/admin/deploy/options") return jsonResponse({ capabilities: [], engines: [], platform: { os: "linux", arch: "x64", nvidia: false } });
      if (path === "/admin/packs/catalog") return jsonResponse({ packs: [] });
      if (path === "/admin/packs/status") return jsonResponse({ packs: [] });
      if (path === "/admin/packs/policy") return jsonResponse({ max_model_parameters_b: 4, system_reserved_memory_mb: 8192 });
      if (path === "/admin/ops/reconcile") return jsonResponse({ ok: true });
      if (path === "/admin/security/status") return jsonResponse({ mode: "off", keys: [] });
      return jsonResponse({}, 404);
    }));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { SettingsWorkbench } = await import("./SettingsWorkbench");
    render(<QueryClientProvider client={qc}><SettingsWorkbench /></QueryClientProvider>);
    fireEvent.click(await screen.findByTestId("settings-advanced-toggle"));
    const btn = await screen.findByTestId("settings-ops-reconcile");
    fireEvent.click(btn);
    fireEvent.click(btn);   // 同 tick 双击
    await waitFor(() => expect(posts.filter((p) => p.path === "/admin/ops/reconcile").length).toBe(1));
    await new Promise((r) => setTimeout(r, 60));
    expect(posts.filter((p) => p.path === "/admin/ops/reconcile").length).toBe(1);
  });
});

describe("W3 C3 A2 回归：非法 JSON 不死锁，改对后可存", () => {
  it("非法 argv → 校验拒绝且保存钮不锁死；改对后再存发出 PUT", async () => {
    const puts: unknown[] = [];
    stubLocal({ puts });
    renderLocal();
    const btn = await screen.findByTestId("param-save");
    await waitFor(() => expect(btn).not.toBeDisabled());
    fireEvent.click(screen.getByTestId("param-advanced"));   // 展开 argv 高级折叠
    await act(async () => {
      fireEvent.change(screen.getByTestId("param-argv"), { target: { value: "{not json" } });
    });
    fireEvent.click(btn);
    await waitFor(() => expect(screen.getByTestId("param-save-note").textContent).toContain("解析失败"));
    expect(btn).not.toBeDisabled();                       // A2：无死锁（未发写、锁未持）
    expect(puts.length).toBe(0);
    await act(async () => {
      fireEvent.change(screen.getByTestId("param-argv"),
        { target: { value: JSON.stringify(["synth-engine"]) } });
    });
    fireEvent.click(btn);
    await waitFor(() => expect(puts.length).toBe(1));     // 改对后正常发出写
  });
});

describe("W3 C3 A1 Settings 脏注册 wiring", () => {
  it("上传有效导出 → route settings 脏在册（Shell 守卫据此触发）", async () => {
    const posts: { path: string; method: string }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      const method = init?.method ?? "GET";
      if (method === "POST") posts.push({ path, method });
      if (path === "/api/status") return jsonResponse(STATUS_OK);
      if (path === "/admin/engines") return jsonResponse(ENGINES);
      if (path === "/api/engines") return jsonResponse(RUNTIME);
      if (path === "/api/gpu") return jsonResponse({ mode: "idle", exclusive: [], shared: [], source: "x", vram_used_mb: null, vram_total_mb: null, util_pct: null, host: { source: "x", state: "ok", gpus: [] } });
      if (path === "/admin/deploy/options") return jsonResponse({ capabilities: [], engines: [], platform: { os: "linux", arch: "x64", nvidia: false } });
      if (path === "/admin/packs/catalog") return jsonResponse({ packs: [] });
      if (path === "/admin/packs/status") return jsonResponse({ packs: [] });
      if (path === "/admin/packs/policy") return jsonResponse({ max_model_parameters_b: 4, system_reserved_memory_mb: 8192 });
      if (path === "/admin/security/status") return jsonResponse({ mode: "off", keys: [] });
      if (path === "/admin/config/version") return jsonResponse({ instance: "i1", config_version: 3 });
      if (path === "/admin/config/export") return jsonResponse(EXPORT_BODY);
      if (path === "/admin/config/diff") return jsonResponse({ diff: [] });
      return jsonResponse({}, 404);
    }));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { SettingsWorkbench } = await import("./SettingsWorkbench");
    const { isRouteDirty } = await import("../lib/dirtyForm");
    render(<QueryClientProvider client={qc}><SettingsWorkbench /></QueryClientProvider>);
    fireEvent.click(await screen.findByTestId("settings-advanced-toggle"));
    const input = await screen.findByTestId("settings-config-upload") as HTMLInputElement;
    // jsdom 25 无 File.prototype.text（浏览器有）——测试桩补齐（内容即导出体）
    const proto = File.prototype as unknown as Record<string, unknown>;
    const hadText = "text" in proto;
    proto.text = async () => JSON.stringify(EXPORT_BODY);
    try {
      const file = new File([JSON.stringify(EXPORT_BODY)], "synth-export.json", { type: "application/json" });
      await act(async () => { fireEvent.change(input, { target: { files: [file] } }); });
      await waitFor(() => expect(isRouteDirty("settings")).toBe(true));   // A1 wiring 钉
    } finally {
      if (hadText) delete proto.text; else delete proto.text;
    }
  });
});
